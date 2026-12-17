"""Логи и Sentry (задача #24).

Логи — по строке JSON в stdout: их собирает Docker (`docker compose logs`) и любой сборщик логов на хостинге.
Что пишем о запросе: метод, ШАБЛОН пути (`/api/goals/{goal_id}`), статус, время. Чего не пишем никогда:
строку параметров (в ссылке входа там одноразовый токен), тела запросов, cookie, почту, тексты целей и ответов ИИ.
Поэтому стандартный лог доступа uvicorn выключен (docker/entrypoint.sh, --no-access-log): он пишет путь
вместе с параметрами.

Sentry включается, только если задан SENTRY_DSN. Личные данные не отправляются (send_default_pii=False),
а scrub_event дополнительно вырезает из события cookie, заголовки входа, параметры и тело запроса.
"""

import json
import logging
import sys
import time
from datetime import UTC, datetime

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

QUIET_PATHS = {"/health", "/ready", "/favicon.ico"}
SENSITIVE_HEADERS = {"cookie", "authorization", "x-user-id", "set-cookie"}
STD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName", "color_message"}

log = logging.getLogger("stupeni.http")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        data.update({k: v for k, v in vars(record).items() if k not in STD_ATTRS and not k.startswith("_")})
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Для чтения глазами (LOG_FORMAT=text): та же строка, поля — в конце как ключ=значение."""

    def __init__(self):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        extra = {k: v for k, v in vars(record).items() if k not in STD_ATTRS and not k.startswith("_")}
        return line + "".join(f" {k}={v}" for k, v in extra.items())


def configure_logging(fmt: str = "json", level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # пишет путь с параметрами — заменён RequestLog
    logging.getLogger("httpx").setLevel(logging.WARNING)  # иначе пишет каждый запрос к Claude API и Resend


class RequestLog(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", None) or ("unmatched" if status == 404 else request.url.path)
            level = logging.DEBUG if request.url.path in QUIET_PATHS else logging.INFO
            log.log(
                level,
                "http",
                extra={
                    "method": request.method,
                    "path": path,
                    "status": status,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )


def scrub_event(event: dict, hint: dict | None = None) -> dict:
    """Перед отправкой в Sentry: никаких cookie, токенов, параметров, тел запросов и данных пользователя."""
    req = event.get("request")
    if isinstance(req, dict):
        req.pop("cookies", None)
        req.pop("data", None)
        req.pop("query_string", None)
        if isinstance(req.get("url"), str):
            req["url"] = req["url"].split("?", 1)[0]
        headers = req.get("headers")
        if isinstance(headers, dict):
            req["headers"] = {k: v for k, v in headers.items() if k.lower() not in SENSITIVE_HEADERS}
    event.pop("user", None)
    return event


def init_sentry(dsn: str, environment: str, release: str) -> bool:
    if not dsn:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=f"stupeni@{release}",
        send_default_pii=False,
        traces_sample_rate=0.0,
        before_send=scrub_event,
    )
    return True
