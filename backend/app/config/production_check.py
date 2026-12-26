"""Production configuration validator (never prints secrets or credentials).

Run manually before deployment:
    cd backend
    .\\venv\\Scripts\\python.exe -m app.config.production_check
"""

import sys

from app.config.settings import Settings, get_settings

INSECURE_JWT_PLACEHOLDERS = frozenset(
    {
        "",
        "replace_with_a_secure_random_secret",
        "changeme",
        "secret",
        "dev-secret",
    }
)


def validate_production_config(settings: Settings) -> list[str]:
    """Return a list of configuration errors/risks (empty list means production-ready)."""
    issues: list[str] = []

    jwt_key = (settings.jwt_secret_key or "").strip()
    if jwt_key.lower() in INSECURE_JWT_PLACEHOLDERS or len(jwt_key) < 32:
        issues.append("JWT_SECRET_KEY must be replaced with a random secret of at least 32 characters.")

    if settings.is_production and settings.debug:
        issues.append("DEBUG must be false when ENVIRONMENT=production.")

    if settings.is_production and "*" in settings.cors_origins:
        issues.append("CORS_ORIGINS should not use wildcard '*' in production.")

    if settings.is_production and not (settings.payment_webhook_secret or "").strip():
        issues.append("PAYMENT_WEBHOOK_SECRET must be set in production.")

    if settings.is_production and settings.eval_actors_enabled:
        issues.append("EVAL_ACTORS_ENABLED should be false in public production unless temporarily running evaluation.")

    if settings.is_production and settings.database_url.startswith("sqlite"):
        issues.append("DATABASE_URL must point to managed PostgreSQL (not SQLite) in production.")

    return issues


def main() -> int:
    cfg = get_settings()
    issues = validate_production_config(cfg)
    if issues:
        print(f"Production config check found {len(issues)} issue(s) (ENVIRONMENT={cfg.environment}):")
        for idx, issue in enumerate(issues, start=1):
            print(f"  {idx}. {issue}")
        return 1
    print(f"Production config check PASSED (ENVIRONMENT={cfg.environment}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
