"""Part 15 tests: official evaluator hooks (/api/eval/actors), admin overview, production config check."""

import json
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config.production_check import validate_production_config
from app.config.settings import Settings
from app.core.security import create_access_token, decode_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import AccountStatus, Base, User, UserRole


class _DummyPipe:
    def geoadd(self, *args, **kwargs):
        return self

    def hset(self, *args, **kwargs):
        return self

    def execute(self):
        return []


class _DummyRedis:
    def pipeline(self, transaction: bool = False):
        del transaction
        return _DummyPipe()


@pytest.fixture
def p15_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "p15_test.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _rec) -> None:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    def _build_app(eval_enabled: bool) -> tuple[TestClient, Settings]:
        cfg = Settings(
            APP_NAME="Tomato Live",
            ENVIRONMENT="test",
            DEBUG=False,
            DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
            REDIS_URL="redis://localhost:6379/15",
            JWT_SECRET_KEY="part15-test-only-jwt-secret-key-with-sufficient-entropy",
            JWT_ALGORITHM="HS256",
            ACCESS_TOKEN_EXPIRE_MINUTES=30,
            CORS_ORIGINS="http://localhost:5173",
            EVAL_ACTORS_ENABLED=eval_enabled,
        )
        app = create_app(settings=cfg)

        def _db():
            db = sf()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _db
        app.dependency_overrides[get_redis] = lambda: _DummyRedis()
        return TestClient(app), cfg

    with sf() as db:
        adm = User(full_name="Admin P15", email="adm15@example.com", phone_number="+919900000001", password_hash=hash_password("Pass1234!"), role=UserRole.ADMIN, account_status=AccountStatus.ACTIVE)
        cust = User(full_name="Cust P15 Secret", email="cust15@example.com", phone_number="+919900000002", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
        db.add_all([adm, cust])
        db.commit()

    yield {"build_app": _build_app, "adm": adm, "cust": cust}
    engine.dispose()


def test_eval_actors_disabled_by_default_and_enabled_contract(p15_env: dict) -> None:
    # Disabled -> 404 (no public exposure)
    client_off, _ = p15_env["build_app"](False)
    assert client_off.post("/api/eval/actors", json={"riders": 2, "restaurants": 1, "customers": 1}).status_code == 404

    # Enabled -> 201 exact evaluator shape, valid role JWTs, exact rider capacity
    client_on, cfg = p15_env["build_app"](True)
    resp = client_on.post(
        "/api/eval/actors",
        json={
            "riders": 3,
            "restaurants": 2,
            "customers": 2,
            "near": {"lat": 28.199, "lng": 76.619},
            "rider_capacity": 2,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert len(body["riders"]) == 3
    assert len(body["restaurants"]) == 2
    assert len(body["customers"]) == 2

    for r in body["riders"]:
        assert set(r.keys()) == {"id", "token", "capacity"}
        assert r["capacity"] == 2
        assert decode_access_token(r["token"], cfg)["role"] == "rider"
    for rest in body["restaurants"]:
        assert set(rest.keys()) == {"id", "token"}
        assert decode_access_token(rest["token"], cfg)["role"] == "restaurant"
    for c in body["customers"]:
        assert set(c.keys()) == {"id", "token"}
        assert decode_access_token(c["token"], cfg)["role"] == "customer"

    # Never exposes admin role or password hashes
    assert "admin" not in json.dumps(body).lower()
    assert "password" not in json.dumps(body).lower()


def test_admin_overview_rbac_and_zero_pii(p15_env: dict) -> None:
    client, cfg = p15_env["build_app"](False)
    adm_tok, _ = create_access_token(p15_env["adm"].id, UserRole.ADMIN, cfg)
    cust_tok, _ = create_access_token(p15_env["cust"].id, UserRole.CUSTOMER, cfg)

    assert client.get("/api/admin/overview").status_code == 401
    assert client.get("/api/admin/overview", headers={"Authorization": f"Bearer {cust_tok}"}).status_code == 403

    r = client.get("/api/admin/overview", headers={"Authorization": f"Bearer {adm_tok}"})
    assert r.status_code == 200
    body = r.json()
    assert body["users"]["total"] == 2
    assert "dispatch" in body and "features" in body
    raw = json.dumps(body)
    assert "cust15@example.com" not in raw
    assert "Cust P15 Secret" not in raw


def test_production_config_validator_flags_insecure_settings() -> None:
    insecure = Settings(
        ENVIRONMENT="production",
        DEBUG=True,
        DATABASE_URL="sqlite:///tmp.db",
        JWT_SECRET_KEY="replace_with_a_secure_random_secret",
        PAYMENT_WEBHOOK_SECRET="",
        CORS_ORIGINS="*",
        EVAL_ACTORS_ENABLED=True,
    )
    issues = validate_production_config(insecure)
    assert len(issues) == 6
    assert "replace_with_a_secure_random_secret" not in " ".join(issues)

    secure = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASE_URL="postgresql+psycopg://app:pw@db.example:5432/tomato",
        JWT_SECRET_KEY="a" * 48,
        PAYMENT_WEBHOOK_SECRET="non-empty-test-placeholder-value",
        CORS_ORIGINS="https://app.example.com",
        EVAL_ACTORS_ENABLED=False,
    )
    assert validate_production_config(secure) == []
