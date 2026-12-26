"""Order management, state machine, and idempotency endpoints under /api/orders."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.api.auth_dependencies import CurrentUserDep, require_customer, require_roles
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.core.exceptions import BadRequestError
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.order import (
    OrderCreateRequest,
    OrderDetailResponse,
    OrderStatusUpdateRequest,
    PaginatedOrdersResponse,
)
from app.schemas.tracking import TrackingSnapshotResponse
from app.services.order_service import (
    create_order_idempotent,
    get_order_detail_for_user,
    list_orders_for_user,
    transition_order_status,
)
from app.services.tracking_event_service import (
    authorize_order_tracking,
    build_tracking_snapshot,
)
from app.websocket.sse import stream_order_tracking_events

router = APIRouter(prefix="/api/orders", tags=["Orders"])


@router.post(
    "",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new order (idempotent, CUSTOMER only)",
    description=(
        "Creates an order and its line items in a single database transaction using "
        "authoritative menu prices from the database. Requires `Idempotency-Key` header "
        "scoped per authenticated customer. Replaying the same key + payload returns the "
        "original order without creating a duplicate; reusing the key with a different "
        "payload returns HTTP 409."
    ),
    responses={
        status.HTTP_200_OK: {
            "model": OrderDetailResponse,
            "description": "Idempotent replay returning the previously created order.",
        },
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Missing/invalid Idempotency-Key or cross-restaurant menu item.",
        },
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Authentication required.",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Only customer accounts may place orders.",
        },
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Restaurant or menu item not found.",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "Idempotency conflict, unavailable restaurant, or unavailable item.",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "Request validation failed.",
        },
    },
)
def create_order(
    payload: OrderCreateRequest,
    response: Response,
    db: DbSessionDep,
    customer: Annotated[User, Depends(require_customer)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OrderDetailResponse:
    """Create a customer order with database-enforced idempotency."""
    if not idempotency_key or not idempotency_key.strip():
        raise BadRequestError("The Idempotency-Key header is required.")

    order_response, is_replay = create_order_idempotent(
        db=db,
        customer=customer,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    else:
        response.status_code = status.HTTP_201_CREATED
        response.headers["X-Idempotent-Replay"] = "false"
    return order_response


@router.get(
    "",
    response_model=PaginatedOrdersResponse,
    status_code=status.HTTP_200_OK,
    summary="List orders scoped to the authenticated role",
    description=(
        "`customer` receives only their own orders. "
        "`restaurant` receives only orders for restaurants they own. "
        "`admin` receives all orders. `rider` receives HTTP 403 on this collection endpoint."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def list_orders(
    db: DbSessionDep,
    current_user: CurrentUserDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedOrdersResponse:
    """Return paginated orders authorized for the authenticated user."""
    return list_orders_for_user(db, user=current_user, page=page, page_size=page_size)


@router.get(
    "/{order_id}",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get order details and status history",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_order_detail(
    order_id: uuid.UUID,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> OrderDetailResponse:
    """Return order details, items, totals, and status history if authorized."""
    return get_order_detail_for_user(db, order_id=order_id, user=current_user)


@router.post(
    "/{order_id}/status",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Transition order status (RESTAURANT owner, assigned RIDER, or ADMIN)",
    description=(
        "Applies a validated state-machine transition and records an OrderStatusHistory entry.\n\n"
        "- **Restaurant owner / Admin:** `pending -> confirmed|cancelled` (verified payment required "
        "before `confirmed`), `confirmed -> preparing|cancelled`, `preparing -> ready_for_pickup|cancelled` "
        "(atomically inserts `order_ready` into `dispatch_outbox_events`).\n"
        "- **Assigned Rider only:** `assigned -> picked_up`, `picked_up -> in_transit|delivered`, "
        "`in_transit -> delivered` (releases rider active order count and availability on `delivered`).\n\n"
        "**Official external status mapping (`external_status`):** "
        "`pending -> PLACED`, `confirmed/preparing -> ACCEPTED`, "
        "`ready_for_pickup/assigned -> READY`, `picked_up/in_transit -> PICKED_UP`, "
        "`delivered -> DELIVERED`, `cancelled -> CANCELLED`."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
    },
)
def update_order_status(
    order_id: uuid.UUID,
    payload: OrderStatusUpdateRequest,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    actor: Annotated[
        User,
        Depends(require_roles(UserRole.RESTAURANT, UserRole.RIDER, UserRole.ADMIN)),
    ],
) -> OrderDetailResponse:
    """Advance an order to its next valid lifecycle status."""
    return transition_order_status(
        db=db,
        order_id=order_id,
        target_status=payload.status,
        actor=actor,
        redis=redis,
        settings=settings,
    )


@router.get(
    "/{order_id}/tracking",
    response_model=TrackingSnapshotResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authoritative tracking snapshot and approximate ETA",
    description=(
        "Returns the current order status (`order_status` and `external_status`), "
        "restaurant and delivery destination coordinates, non-PII assigned rider summary, "
        "fresh/stale latest rider GPS coordinates, approximate Haversine ETA, and status history."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_order_tracking_snapshot(
    order_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
) -> TrackingSnapshotResponse:
    """Return authoritative tracking snapshot for an authorized actor."""
    authorize_order_tracking(db, order_id=order_id, actor=current_user)
    return build_tracking_snapshot(db, redis, order_id=order_id, settings=settings)


@router.get(
    "/{order_id}/track",
    summary="Stream real-time order tracking updates via Server-Sent Events (SSE)",
    description=(
        "Opens a `text/event-stream` SSE connection authenticated via the standard "
        "`Authorization: Bearer <jwt>` header (never pass JWTs in URL query params).\n\n"
        "- Sends an initial `tracking_snapshot` (or replays missed events strictly after "
        "`Last-Event-ID` from Redis Streams).\n"
        "- Streams subsequent `order_status_updated`, `rider_location_updated`, "
        "`eta_updated`, `order_delivered`, and `order_cancelled` events via Redis Pub/Sub.\n"
        "- Sends periodic `: heartbeat` comments while idle and releases the DB session "
        "before streaming begins.\n"
        "- Note: Swagger UI cannot interactively hold open authenticated `text/event-stream` "
        "sessions well; test using `curl -N -H \"Authorization: Bearer <token>\" "
        "http://127.0.0.1:8000/api/orders/<order_id>/track` or the React Live Tracking UI."
    ),
    responses={
        status.HTTP_200_OK: {
            "content": {"text/event-stream": {}},
            "description": "Server-Sent Events tracking stream.",
        },
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def track_order_sse(
    order_id: uuid.UUID,
    request: Request,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Authenticate, authorize, release DB session, and stream SSE tracking events."""
    authorize_order_tracking(db, order_id=order_id, actor=current_user)
    snapshot = build_tracking_snapshot(db, redis, order_id=order_id, settings=settings)
    # Release the SQLAlchemy session BEFORE entering the long-lived SSE stream.
    db.close()

    generator = stream_order_tracking_events(
        request=request,
        redis=redis,
        order_id=order_id,
        initial_snapshot=snapshot,
        settings=settings,
        last_event_id=last_event_id,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
