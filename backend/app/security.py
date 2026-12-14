"""Заголовки безопасности (задача #16).

- Страница интерфейса: CSP разрешает только свой встроенный скрипт (по sha256-хешу), стили и шрифты Google Fonts,
  запросы только к своему серверу. Даже если где-то в интерфейсе ответ ИИ окажется вставлен как HTML,
  внедрённый скрипт браузер не выполнит.
- Ответы API: CSP «ничего не загружать» — JSON не должен становиться страницей.
- /docs и /redoc: Swagger грузится с CDN, поэтому там только запрет встраивания во фреймы.
- Везде: nosniff, запрет фреймов, строгий Referrer-Policy; в production ещё HSTS.
"""

import base64
import hashlib
import re
from functools import cache
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

COMMON = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), geolocation=(), payment=()",
}
LOCKDOWN = "frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
API_CSP = "default-src 'none'; " + LOCKDOWN
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
HSTS = "max-age=31536000; includeSubDomains"

_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)


@cache
def _script_hashes(path: str, mtime: float) -> tuple[str, ...]:
    html = Path(path).read_text(encoding="utf-8")
    return tuple(
        "'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'"
        for s in _SCRIPT.findall(html)
    )


def page_csp(index: Path) -> str:
    hashes = " ".join(_script_hashes(str(index), index.stat().st_mtime))
    return "; ".join(
        [
            "default-src 'self'",
            f"script-src {hashes}",
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "font-src https://fonts.gstatic.com",
            "img-src 'self' data:",
            "connect-src 'self'",
            "form-action 'self'",
            LOCKDOWN,
        ]
    )


class SecurityHeaders(BaseHTTPMiddleware):
    def __init__(self, app, *, production: bool, index_path) -> None:
        super().__init__(app)
        self.production = production
        self.index_path = index_path

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        for k, v in COMMON.items():
            response.headers.setdefault(k, v)
        path = request.url.path
        if path == "/":
            csp = page_csp(self.index_path())
        elif path.startswith(DOCS_PATHS):
            csp = LOCKDOWN
        else:
            csp = API_CSP
        response.headers.setdefault("Content-Security-Policy", csp)
        if self.production:
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        return response
