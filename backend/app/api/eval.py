"""Evaluation actor seeding endpoint (POST /api/eval/actors), strictly gated by EVAL_ACTORS_ENABLED."""

import math
import random
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.core.exceptions import NotFoundError
from app.core.security import create_access_token, hash_password
from app.models.enums import (
    AccountStatus,
    RestaurantOperatingStatus,
    RiderAvailability,
    UserRole,
    VehicleType,
)
from app.models.restaurant import MenuItem, Restaurant
from app.models.rider import RiderProfile
from app.models.user import User
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key

router = APIRouter(prefix="/api/eval", tags=["Evaluation Hooks"])


class EvalCenterCoords(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)


class EvalActorsRequest(BaseModel):
    riders: int = Field(default=0, ge=0, le=500)
    restaurants: int = Field(default=0, ge=0, le=100)
    customers: int = Field(default=0, ge=0, le=500)
    near: EvalCenterCoords = Field(default_factory=lambda: EvalCenterCoords(lat=28.199, lng=76.619))
    rider_capacity: int = Field(default=2, ge=1, le=10)


class EvalRiderOut(BaseModel):
    id: str
    token: str
    capacity: int


class EvalSimpleActorOut(BaseModel):
    id: str
    token: str


class EvalActorsResponse(BaseModel):
    riders: list[EvalRiderOut]
    restaurants: list[EvalSimpleActorOut]
    customers: list[EvalSimpleActorOut]


def _jitter_coords(rng: random.Random, lat: float, lng: float, max_km: float = 2.0) -> tuple[float, float]:
    angle = rng.uniform(0.0, 2.0 * math.pi)
    dist = rng.uniform(0.05, max_km)
    dlat = (dist / 111.0) * math.cos(angle)
    dlng = (dist / max(20.0, 111.0 * math.cos(math.radians(lat)))) * math.sin(angle)
    return round(max(-89.9, min(89.9, lat + dlat)), 6), round(max(-179.9, min(179.9, lng + dlng)), 6)


@router.post(
    "/actors",
    response_model=EvalActorsResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Seed evaluation riders, restaurants, and customers (requires EVAL_ACTORS_ENABLED=true)",
    description=(
        "Evaluation actor seeding hook. Disabled by default (`HTTP 404` when "
        "`EVAL_ACTORS_ENABLED=false`). Never creates admin accounts."
    ),
)
def create_eval_actors(
    payload: EvalActorsRequest,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> EvalActorsResponse:
    if not settings.eval_actors_enabled:
        raise NotFoundError("Evaluation actors endpoint is disabled.")

    run_tag = uuid.uuid4().hex[:8]
    rng = random.Random(int(run_tag, 16))
    # Compute one Argon2id hash per batch so 160 actors seed rapidly without blocking.
    shared_pw_hash = hash_password(f"EvalPass-{uuid.uuid4().hex}!")
    now_dt = datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()

    rider_rows: list[tuple[User, RiderProfile, float, float]] = []
    for idx in range(payload.riders):
        u = User(
            full_name=f"Eval Rider {run_tag}-{idx}",
            email=f"eval-rider-{run_tag}-{idx}@example.invalid",
            phone_number=f"+919000{idx:06d}",
            password_hash=shared_pw_hash,
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(u)
        db.flush()
        rp = RiderProfile(
            user_id=u.id,
            vehicle_type=VehicleType.MOTORCYCLE,
            availability_status=RiderAvailability.AVAILABLE,
            max_order_capacity=payload.rider_capacity,
            current_active_order_count=0,
        )
        db.add(rp)
        db.flush()
        rlat, rlng = _jitter_coords(rng, payload.near.lat, payload.near.lng)
        rider_rows.append((u, rp, rlat, rlng))

    rest_rows: list[tuple[User, Restaurant]] = []
    for idx in range(payload.restaurants):
        u = User(
            full_name=f"Eval Owner {run_tag}-{idx}",
            email=f"eval-rest-{run_tag}-{idx}@example.invalid",
            phone_number=f"+919100{idx:06d}",
            password_hash=shared_pw_hash,
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(u)
        db.flush()
        slat, slng = _jitter_coords(rng, payload.near.lat, payload.near.lng, max_km=1.5)
        rest = Restaurant(
            owner_user_id=u.id,
            name=f"Eval Kitchen {run_tag}-{idx}",
            address=f"Eval Street {idx}",
            latitude=Decimal(str(slat)),
            longitude=Decimal(str(slng)),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add(rest)
        db.flush()
        db.add(
            MenuItem(
                restaurant_id=rest.id,
                name="Eval Signature Dish",
                description="Seeded dish for evaluation testing",
                price=Decimal("210.00"),
                is_available=True,
            )
        )
        rest_rows.append((u, rest))

    cust_rows: list[User] = []
    for idx in range(payload.customers):
        u = User(
            full_name=f"Eval Customer {run_tag}-{idx}",
            email=f"eval-cust-{run_tag}-{idx}@example.invalid",
            phone_number=f"+919200{idx:06d}",
            password_hash=shared_pw_hash,
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(u)
        db.flush()
        cust_rows.append(u)

    db.commit()

    # Best-effort Redis GEO seeding strictly outside DB locks.
    if redis is not None and rider_rows:
        try:
            pipe = redis.pipeline(transaction=False)
            for _, rp, rlat, rlng in rider_rows:
                rid_s = str(rp.id)
                pipe.geoadd(RIDER_GEO_KEY, (rlng, rlat, rid_s))
                pipe.hset(RIDER_LAST_SEEN_KEY, rid_s, str(now_ts))
                pipe.hset(
                    _meta_key(rid_s),
                    mapping={
                        "rider_id": rid_s,
                        "lat": str(rlat),
                        "lng": str(rlng),
                        "recorded_at": now_dt.isoformat(),
                        "last_seen_ts": str(now_ts),
                    },
                )
            pipe.execute()
        except Exception:
            pass

    riders_out = [
        EvalRiderOut(
            id=str(rp.id),
            token=create_access_token(u.id, UserRole.RIDER, settings)[0],
            capacity=rp.max_order_capacity,
        )
        for u, rp, _, _ in rider_rows
    ]
    restaurants_out = [
        EvalSimpleActorOut(
            id=str(rest.id),
            token=create_access_token(u.id, UserRole.RESTAURANT, settings)[0],
        )
        for u, rest in rest_rows
    ]
    customers_out = [
        EvalSimpleActorOut(
            id=str(u.id),
            token=create_access_token(u.id, UserRole.CUSTOMER, settings)[0],
        )
        for u in cust_rows
    ]

    return EvalActorsResponse(
        riders=riders_out,
        restaurants=restaurants_out,
        customers=customers_out,
    )
