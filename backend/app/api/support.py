"""AI-powered order support endpoints under /api/support."""

import uuid

from fastapi import APIRouter, Query, status

from app.api.auth_dependencies import CurrentUserDep
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.schemas.common import ErrorResponse
from app.schemas.support import (
    SupportAskRequest,
    SupportAskResponse,
    SupportConversationDetailResponse,
    SupportConversationSummary,
)
from app.services.support_service import (
    ask_support,
    get_conversation_detail_for_user,
    list_conversations_for_user,
)

router = APIRouter(prefix="/api/support", tags=["AI Support"])


@router.post(
    "/ask",
    response_model=SupportAskResponse,
    status_code=status.HTTP_200_OK,
    summary="Ask the data-grounded AI order support assistant",
    description=(
        "Answers order support questions (such as 'Where is my order?' or 'Why is my order late?') "
        "using allowlisted, authorization-checked backend tools grounded in PostgreSQL and real-time "
        "tracking/ETA data. Uses an external OpenAI-compatible LLM when `AI_API_KEY` is configured "
        "and falls back cleanly to a deterministic grounded engine otherwise."
    ),
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse},
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
    },
)
def ask_support_assistant(
    payload: SupportAskRequest,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
) -> SupportAskResponse:
    """Answer an authenticated user's order support question with real data."""
    return ask_support(
        db,
        redis,
        actor=current_user,
        payload=payload,
        settings=settings,
    )


@router.get(
    "/conversations",
    response_model=list[SupportConversationSummary],
    status_code=status.HTTP_200_OK,
    summary="List support conversations for the authenticated user",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
    },
)
def list_support_conversations(
    db: DbSessionDep,
    current_user: CurrentUserDep,
    limit: int = Query(default=20, ge=1, le=50),
) -> list[SupportConversationSummary]:
    """List support conversations belonging to the authenticated user (or all for ADMIN)."""
    return list_conversations_for_user(db, actor=current_user, limit=limit)


@router.get(
    "/conversations/{conversation_id}",
    response_model=SupportConversationDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get persisted message history for a support conversation",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_support_conversation(
    conversation_id: uuid.UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
) -> SupportConversationDetailResponse:
    """Return bounded message history for an authorized conversation."""
    return get_conversation_detail_for_user(
        db,
        conversation_id=conversation_id,
        actor=current_user,
        max_messages=settings.support_max_history_messages,
    )
