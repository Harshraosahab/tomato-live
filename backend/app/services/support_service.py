"""Support conversation management and order-grounded AI Q&A orchestration."""

import uuid
from datetime import datetime
from typing import Any

from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.models.enums import ConversationStatus, OrderStatus, UserRole
from app.models.mixins import utc_now
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.rider import RiderProfile
from app.models.support import SupportConversation, SupportMessage
from app.api.auth_dependencies import is_read_only_demo_admin
from app.core.constants import DEMO_CUSTOMER_EMAIL
from app.models.user import User
from app.schemas.support import (
    DelayClassificationResult,
    SupportAskRequest,
    SupportAskResponse,
    SupportConversationDetailResponse,
    SupportConversationSummary,
    SupportMessageResponse,
)
from app.services.ai_provider_service import generate_support_answer
from app.services.order_state_machine import to_external_status
from app.services.support_tool_service import run_grounded_order_tools

ACTIVE_STATUSES = (
    OrderStatus.PENDING,
    OrderStatus.CONFIRMED,
    OrderStatus.PREPARING,
    OrderStatus.READY_FOR_PICKUP,
    OrderStatus.ASSIGNED,
    OrderStatus.PICKED_UP,
    OrderStatus.IN_TRANSIT,
)


def _get_or_create_conversation(
    db: Session,
    *,
    actor: User,
    conversation_id: uuid.UUID | None,
    order_id: uuid.UUID | None,
) -> SupportConversation:
    if conversation_id is not None:
        conv = db.get(SupportConversation, conversation_id)
        if conv is None:
            raise NotFoundError("Support conversation not found.")
        if actor.role != UserRole.ADMIN and conv.customer_user_id != actor.id:
            raise NotFoundError("Support conversation not found.")
        if order_id is not None and conv.order_id is None:
            conv.order_id = order_id
        return conv

    conv = SupportConversation(
        customer_user_id=actor.id,
        order_id=order_id,
        conversation_status=ConversationStatus.OPEN,
    )
    db.add(conv)
    db.flush()
    return conv


def _find_authorized_orders(db: Session, *, actor: User, limit: int = 10) -> list[Order]:
    stmt = select(Order).order_by(Order.created_at.desc()).limit(limit)
    if actor.role == UserRole.CUSTOMER:
        stmt = stmt.where(Order.customer_user_id == actor.id)
    elif actor.role == UserRole.RESTAURANT:
        owned_ids = select(Restaurant.id).where(Restaurant.owner_user_id == actor.id)
        stmt = stmt.where(Order.restaurant_id.in_(owned_ids))
    elif actor.role == UserRole.RIDER:
        profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == actor.id))
        if profile is None:
            return []
        stmt = stmt.where(Order.assigned_rider_id == profile.id)
    # ADMIN may query recent orders across the platform.
    return list(db.scalars(stmt).all())


def _load_recent_history(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    max_messages: int,
) -> list[SupportMessage]:
    rows = db.scalars(
        select(SupportMessage)
        .where(SupportMessage.conversation_id == conversation_id)
        .order_by(SupportMessage.created_at.desc())
        .limit(max_messages)
    ).all()
    return list(reversed(rows))


def _serialize_message(msg: SupportMessage) -> SupportMessageResponse:
    return SupportMessageResponse(
        id=msg.id,
        sender_role=msg.sender_role,
        content=msg.content,
        order_id=msg.order_id,
        delay_category=msg.delay_category,
        tools_used=list(msg.tools_used or []),
        grounded_in_order_data=bool(msg.grounded_in_order_data),
        provider=msg.provider,
        created_at=msg.created_at,
    )


def ask_support(
    db: Session,
    redis: Redis | None,
    *,
    actor: User,
    payload: SupportAskRequest,
    settings: Settings,
    now: datetime | None = None,
) -> SupportAskResponse:
    """Process an authenticated support question using authorized order tools and AI/fallback."""
    if len(payload.question) > settings.support_max_question_length:
        raise BadRequestError(
            f"Question exceeds maximum length of {settings.support_max_question_length} characters."
        )

    now_dt = now or utc_now()
    conv = _get_or_create_conversation(
        db,
        actor=actor,
        conversation_id=payload.conversation_id,
        order_id=payload.order_id,
    )
    history_rows = _load_recent_history(
        db,
        conversation_id=conv.id,
        max_messages=settings.support_max_history_messages,
    )
    history_dicts = [
        {"sender_role": r.sender_role, "content": r.content} for r in history_rows
    ]

    # Persist user turn inside the conversation.
    user_msg = SupportMessage(
        conversation_id=conv.id,
        sender_role="user",
        content=payload.question,
        order_id=payload.order_id,
        tools_used=[],
        grounded_in_order_data=False,
        provider="user",
        created_at=now_dt,
    )
    db.add(user_msg)
    db.flush()

    target_order_id = payload.order_id or conv.order_id
    needs_clarification = False
    candidate_ids: list[uuid.UUID] = []

    if target_order_id is None:
        recent = _find_authorized_orders(db, actor=actor, limit=10)
        active = [o for o in recent if o.order_status in ACTIVE_STATUSES]
        if len(active) == 1:
            target_order_id = active[0].id
        elif len(active) > 1:
            needs_clarification = True
            candidate_ids = [o.id for o in active[:5]]
        elif recent:
            target_order_id = recent[0].id

    if target_order_id is None:
        if needs_clarification:
            choices = ", ".join(str(oid)[:8] for oid in candidate_ids)
            answer = (
                f"I found {len(candidate_ids)} active orders on your account ({choices}). "
                "Please specify which order you'd like help with so I can check its live status."
            )
        else:
            answer = (
                "I couldn't find any matching orders on your account yet. "
                "Please place an order or provide a valid order ID you have access to."
            )
        assistant_msg = SupportMessage(
            conversation_id=conv.id,
            sender_role="assistant",
            content=answer,
            order_id=None,
            delay_category=None,
            tools_used=[],
            grounded_in_order_data=False,
            provider="deterministic_fallback",
            created_at=now_dt,
        )
        db.add(assistant_msg)
        db.commit()
        return SupportAskResponse(
            answer=answer,
            conversation_id=conv.id,
            order_id=None,
            order_status=None,
            external_status=None,
            eta=None,
            delay_classification=None,
            tools_used=[],
            grounded_in_order_data=False,
            needs_clarification=needs_clarification,
            candidate_order_ids=candidate_ids,
            provider="deterministic_fallback",
            created_at=now_dt,
        )

    # Execute allowlisted, strictly authorized backend tools (raises 404/403 if unauthorized).
    tool_outputs = run_grounded_order_tools(
        order_id=target_order_id,
        db=db,
        redis=redis,
        actor=actor,
        settings=settings,
        now=now_dt,
    )

    conv.order_id = target_order_id
    user_msg.order_id = target_order_id

    answer, tools_used, provider = generate_support_answer(
        question=payload.question,
        order_id=target_order_id,
        history=history_dicts,
        tool_outputs=tool_outputs,
        db=db,
        redis=redis,
        actor=actor,
        settings=settings,
        now=now_dt,
    )

    status_data = tool_outputs["get_order_status"]
    tracking_data = tool_outputs["get_order_tracking"]
    delay_raw = tool_outputs["classify_delivery_delay"]
    delay_obj = DelayClassificationResult.model_validate(delay_raw)
    order_status = OrderStatus(status_data["order_status"])
    external_status = to_external_status(order_status)

    assistant_msg = SupportMessage(
        conversation_id=conv.id,
        sender_role="assistant",
        content=answer,
        order_id=target_order_id,
        delay_category=delay_obj.category.value,
        tools_used=tools_used,
        grounded_in_order_data=True,
        provider=provider,
        created_at=now_dt,
    )
    db.add(assistant_msg)
    db.commit()

    return SupportAskResponse(
        answer=answer,
        conversation_id=conv.id,
        order_id=target_order_id,
        order_status=order_status,
        external_status=external_status,
        eta=tracking_data.get("eta"),
        delay_classification=delay_obj,
        tools_used=tools_used,
        grounded_in_order_data=True,
        needs_clarification=False,
        candidate_order_ids=[],
        provider=provider,
        created_at=now_dt,
    )


def list_conversations_for_user(
    db: Session,
    *,
    actor: User,
    limit: int = 20,
) -> list[SupportConversationSummary]:
    stmt = (
        select(SupportConversation)
        .order_by(SupportConversation.updated_at.desc())
        .limit(limit)
    )
    if is_read_only_demo_admin(actor):
        demo_customer_ids = select(User.id).where(User.email == DEMO_CUSTOMER_EMAIL)
        stmt = stmt.where(SupportConversation.customer_user_id.in_(demo_customer_ids))
    elif actor.role != UserRole.ADMIN:
        stmt = stmt.where(SupportConversation.customer_user_id == actor.id)
    convs = db.scalars(stmt).all()
    if not convs:
        return []
    conv_ids = [c.id for c in convs]
    counts_rows = db.execute(
        select(SupportMessage.conversation_id, func.count(SupportMessage.id))
        .where(SupportMessage.conversation_id.in_(conv_ids))
        .group_by(SupportMessage.conversation_id)
    ).all()
    counts = {cid: int(cnt) for cid, cnt in counts_rows}
    return [
        SupportConversationSummary(
            id=c.id,
            order_id=c.order_id,
            conversation_status=c.conversation_status,
            message_count=counts.get(c.id, 0),
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in convs
    ]


def get_conversation_detail_for_user(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    actor: User,
    max_messages: int,
) -> SupportConversationDetailResponse:
    conv = db.scalar(
        select(SupportConversation).where(SupportConversation.id == conversation_id)
    )
    if conv is None:
        raise NotFoundError("Support conversation not found.")
    if is_read_only_demo_admin(actor):
        owner = db.get(User, conv.customer_user_id)
        if owner is None or owner.email.strip().lower() != DEMO_CUSTOMER_EMAIL:
            raise NotFoundError("Support conversation not found.")
    elif actor.role != UserRole.ADMIN and conv.customer_user_id != actor.id:
        raise NotFoundError("Support conversation not found.")

    messages = _load_recent_history(db, conversation_id=conv.id, max_messages=max_messages)
    return SupportConversationDetailResponse(
        id=conv.id,
        order_id=conv.order_id,
        conversation_status=conv.conversation_status,
        messages=[_serialize_message(m) for m in messages],
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )
