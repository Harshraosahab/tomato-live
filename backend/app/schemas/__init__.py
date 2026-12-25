"""Pydantic v2 schemas package."""

from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.common import (
    AppInfoResponse,
    DependencyStatus,
    ErrorBody,
    ErrorResponse,
    LivenessResponse,
    ReadinessResponse,
)
from app.schemas.operations import (
    DispatchOfferResponse,
    IdempotencyRecordResponse,
    PaymentCreate,
    PaymentResponse,
    SupportConversationCreate,
    SupportConversationResponse,
    WebhookEventResponse,
)
from app.schemas.order import (
    OrderCreate,
    OrderItemCreate,
    OrderItemResponse,
    OrderResponse,
    OrderStatusHistoryResponse,
)
from app.schemas.restaurant import (
    MenuItemBase,
    MenuItemCreate,
    MenuItemResponse,
    RestaurantBase,
    RestaurantCreate,
    RestaurantResponse,
)
from app.schemas.rider import (
    RiderLocationCreate,
    RiderLocationResponse,
    RiderProfileCreate,
    RiderProfileResponse,
)
from app.schemas.user import UserBase, UserCreate, UserResponse

__all__ = [
    "AppInfoResponse",
    "DependencyStatus",
    "DispatchOfferResponse",
    "ErrorBody",
    "ErrorResponse",
    "IdempotencyRecordResponse",
    "LoginRequest",
    "LivenessResponse",
    "MenuItemBase",
    "MenuItemCreate",
    "MenuItemResponse",
    "OrderCreate",
    "OrderItemCreate",
    "OrderItemResponse",
    "OrderResponse",
    "OrderStatusHistoryResponse",
    "PaymentCreate",
    "PaymentResponse",
    "ReadinessResponse",
    "RegisterRequest",
    "RestaurantBase",
    "RestaurantCreate",
    "RestaurantResponse",
    "RiderLocationCreate",
    "RiderLocationResponse",
    "RiderProfileCreate",
    "RiderProfileResponse",
    "SupportConversationCreate",
    "SupportConversationResponse",
    "TokenResponse",
    "UserBase",
    "UserCreate",
    "UserResponse",
    "WebhookEventResponse",
]
