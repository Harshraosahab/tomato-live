"""Aggregated router for API v1."""

from fastapi import APIRouter

from app.api.v1 import health
from app.core.constants import API_V1_PREFIX

api_v1_router = APIRouter(prefix=API_V1_PREFIX)
api_v1_router.include_router(health.router)
