"""Comprehensive tests for authentication (Argon2id + JWT) and role-based authorization."""

from collections.abc import Generator
from datetime import timedelta

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.auth_dependencies import require_admin, require_restaurant
from app.config.settings import Settings
from app.core.security import create_access_token, hash_password
from app.database.session import get_db
from app.main import create_app
from app.models import AccountStatus, Base, RiderProfile, User, UserRole, VehicleType


@pytest.fixture
def auth_settings() -> Settings:
    """Isolated settings with a dedicated test JWT secret."""
    return Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL="sqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="test-only-jwt-secret-key-with-sufficient-entropy-for-hs256",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
    )


@pytest.fixture
def auth_db_session() -> Generator[Session, None, None]:
    """Isolated SQLite in-memory DB shared across TestClient requests via StaticPool."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def auth_client(
    auth_settings: Settings,
    auth_db_session: Session,
) -> Generator[TestClient, None, None]:
    """TestClient wired with isolated DB and test-only RBAC probe routes."""
    app = create_app(settings=auth_settings)

    # Override DB dependency with isolated in-memory session.
    def _override_get_db() -> Generator[Session, None, None]:
        yield auth_db_session

    app.dependency_overrides[get_db] = _override_get_db

    # Mount test-only role-protected endpoints to verify RBAC enforcement without
    # polluting production OpenAPI routes.
    probe_router = APIRouter(prefix="/_test/rbac")

    @probe_router.get("/admin-only")
    def admin_only_probe(user: User = Depends(require_admin)) -> dict[str, str]:
        return {"role": user.role.value, "email": user.email}

    @probe_router.get("/restaurant-only")
    def restaurant_only_probe(user: User = Depends(require_restaurant)) -> dict[str, str]:
        return {"role": user.role.value, "email": user.email}

    app.include_router(probe_router)

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def _register_payload(
    *,
    full_name: str = "Aarav Sharma",
    email: str = "aarav@example.com",
    phone_number: str = "+919876543210",
    password: str = "StrongPass123!",
    role: str = "customer",
    vehicle_type: str | None = None,
) -> dict:
    data = {
        "full_name": full_name,
        "email": email,
        "phone_number": phone_number,
        "password": password,
        "role": role,
    }
    if vehicle_type is not None:
        data["vehicle_type"] = vehicle_type
    return data


def _provision_user(
    db: Session,
    *,
    email: str,
    password: str,
    role: UserRole,
    account_status: AccountStatus = AccountStatus.ACTIVE,
) -> User:
    user = User(
        full_name=f"{role.value.title()} Account",
        email=email.strip().lower(),
        phone_number="+919000000001",
        password_hash=hash_password(password),
        role=role,
        account_status=account_status,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Registration Tests
# ---------------------------------------------------------------------------

def test_1_customer_registration_succeeds(auth_client: TestClient) -> None:
    resp = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="  Customer@Example.COM ", role="customer"),
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str) and len(body["access_token"]) > 20
    assert body["user"]["email"] == "customer@example.com"
    assert body["user"]["role"] == "customer"
    assert body["user"]["account_status"] == "active"
    assert "password_hash" not in body["user"]
    assert "password" not in body["user"]


def test_2_restaurant_registration_succeeds(auth_client: TestClient) -> None:
    resp = auth_client.post(
        "/api/auth/register",
        json=_register_payload(
            full_name="Spice Kitchen",
            email="kitchen@example.com",
            role="restaurant",
        ),
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["user"]["role"] == "restaurant"
    assert "password_hash" not in body["user"]


def test_3_rider_registration_succeeds_and_creates_profile(
    auth_client: TestClient,
    auth_db_session: Session,
) -> None:
    resp = auth_client.post(
        "/api/auth/register",
        json=_register_payload(
            full_name="Rohan Rider",
            email="rider@example.com",
            role="rider",
            vehicle_type="motorcycle",
        ),
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["user"]["role"] == "rider"

    profile = auth_db_session.scalar(
        select(RiderProfile).where(RiderProfile.user_id == User.id)
        .join(User, User.id == RiderProfile.user_id)
        .where(User.email == "rider@example.com")
    )
    assert profile is not None
    assert profile.vehicle_type == VehicleType.MOTORCYCLE


def test_4_public_admin_registration_rejected(auth_client: TestClient) -> None:
    resp = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="hacker@example.com", role="admin"),
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FORBIDDEN"


def test_5_duplicate_email_rejected_with_409(auth_client: TestClient) -> None:
    first = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="dup@example.com", role="customer"),
    )
    assert first.status_code == 201

    second = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="DUP@example.com", role="customer"),
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CONFLICT"


def test_6_password_is_hashed_with_argon2_not_plaintext(
    auth_client: TestClient,
    auth_db_session: Session,
) -> None:
    raw_password = "SuperUniquePassword#99"
    resp = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="hashcheck@example.com", password=raw_password),
    )
    assert resp.status_code == 201

    user = auth_db_session.scalar(select(User).where(User.email == "hashcheck@example.com"))
    assert user is not None
    assert user.password_hash != raw_password
    assert user.password_hash.startswith("$argon2")


# ---------------------------------------------------------------------------
# Login & Current User (/me) Tests
# ---------------------------------------------------------------------------

def test_7_login_succeeds(auth_client: TestClient) -> None:
    auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="login@example.com", password="LoginPass123!"),
    )
    resp = auth_client.post(
        "/api/auth/login",
        json={"email": "  LOGIN@Example.COM ", "password": "LoginPass123!"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 1800
    assert body["user"]["email"] == "login@example.com"
    assert "password_hash" not in body["user"]


def test_8_login_invalid_password_rejected_generic_error(auth_client: TestClient) -> None:
    auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="wrongpw@example.com", password="CorrectPassword1!"),
    )
    resp = auth_client.post(
        "/api/auth/login",
        json={"email": "wrongpw@example.com", "password": "WrongPassword!"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Invalid email or password."


def test_9_login_unknown_email_rejected_same_generic_error(auth_client: TestClient) -> None:
    resp = auth_client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": "AnyPassword123!"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Invalid email or password."


def test_inactive_account_cannot_login_or_use_old_token(
    auth_client: TestClient,
    auth_db_session: Session,
    auth_settings: Settings,
) -> None:
    user = _provision_user(
        auth_db_session,
        email="disabled@example.com",
        password="ValidPassword1!",
        role=UserRole.CUSTOMER,
        account_status=AccountStatus.SUSPENDED,
    )
    login_resp = auth_client.post(
        "/api/auth/login",
        json={"email": "disabled@example.com", "password": "ValidPassword1!"},
    )
    assert login_resp.status_code == 403

    token, _ = create_access_token(user.id, user.role, auth_settings)
    me_resp = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_resp.status_code == 401


def test_10_me_endpoint_returns_safe_profile(auth_client: TestClient) -> None:
    reg = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="me@example.com", role="customer"),
    ).json()
    token = reg["access_token"]

    resp = auth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == reg["user"]["id"]
    assert body["email"] == "me@example.com"
    assert body["role"] == "customer"
    assert body["account_status"] == "active"
    assert "password_hash" not in body


def test_11_missing_jwt_rejected_401(auth_client: TestClient) -> None:
    resp = auth_client.get("/api/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_12_invalid_jwt_rejected_401(auth_client: TestClient) -> None:
    resp = auth_client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer not.a.valid.jwt.token"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


def test_13_expired_jwt_rejected_401(
    auth_client: TestClient,
    auth_db_session: Session,
    auth_settings: Settings,
) -> None:
    user = _provision_user(
        auth_db_session,
        email="expired@example.com",
        password="ValidPassword1!",
        role=UserRole.CUSTOMER,
    )
    expired_token, _ = create_access_token(
        user.id,
        user.role,
        auth_settings,
        expires_delta=timedelta(minutes=-5),
    )
    resp = auth_client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHORIZED"


# ---------------------------------------------------------------------------
# Role-Based Authorization (RBAC) Tests
# ---------------------------------------------------------------------------

def test_14_customer_cannot_access_admin_endpoint(auth_client: TestClient) -> None:
    token = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="cust_rbac@example.com", role="customer"),
    ).json()["access_token"]

    resp = auth_client.get(
        "/_test/rbac/admin-only",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"


def test_15_rider_cannot_access_restaurant_endpoint(auth_client: TestClient) -> None:
    token = auth_client.post(
        "/api/auth/register",
        json=_register_payload(email="rider_rbac@example.com", role="rider"),
    ).json()["access_token"]

    resp = auth_client.get(
        "/_test/rbac/restaurant-only",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"


def test_16_admin_can_access_admin_endpoint(
    auth_client: TestClient,
    auth_db_session: Session,
) -> None:
    _provision_user(
        auth_db_session,
        email="admin@example.com",
        password="AdminStrongPassword1!",
        role=UserRole.ADMIN,
    )
    token = auth_client.post(
        "/api/auth/login",
        json={"email": "admin@example.com", "password": "AdminStrongPassword1!"},
    ).json()["access_token"]

    resp = auth_client.get(
        "/_test/rbac/admin-only",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "admin"


def test_openapi_documents_auth_endpoints_and_bearer_security(auth_client: TestClient) -> None:
    schema = auth_client.get("/openapi.json").json()
    assert "/api/auth/register" in schema["paths"]
    assert "/api/auth/login" in schema["paths"]
    assert "/api/auth/me" in schema["paths"]
    assert "JWTBearer" in schema["components"]["securitySchemes"]
    assert schema["paths"]["/api/auth/me"]["get"]["security"] == [{"JWTBearer": []}]
