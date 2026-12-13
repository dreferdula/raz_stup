"""Проверки живости.

/health — процесс жив (для Docker healthcheck и балансировщика), базу не трогает.
/ready  — сервер готов принимать запросы: база доступна. Иначе 503.
"""

from fastapi import APIRouter, Response, status

from app import db
from app.config import get_settings

router = APIRouter(tags=["служебное"])


@router.get("/health")
def health() -> dict:
    s = get_settings()
    return {"status": "ok", "version": s.app_version, "environment": s.environment}


@router.get("/ready")
def ready(response: Response) -> dict:
    ok = db.ping()
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if ok else "unavailable", "db": "ok" if ok else "down"}
