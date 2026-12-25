"""Reusable FastAPI dependency injection providers."""

from typing import Annotated

from fastapi import Depends
from redis import Redis
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.database.redis import get_redis
from app.database.session import get_db

SettingsDep = Annotated[Settings, Depends(get_settings)]
DbSessionDep = Annotated[Session, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]
