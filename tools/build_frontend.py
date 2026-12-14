"""Собрать интерфейс для сервера: frontend/index.html → frontend/dist/index.html.

Из серверной версии вырезаются промпты агентов (блок между /*<proto>*/ и /*</proto>*/):
на сервере они живут в backend/app/ai/prompts и в браузер не попадают.
Исходный frontend/index.html остаётся целым — это прототип для claude.ai.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC, OUT = ROOT / "frontend" / "index.html", ROOT / "frontend" / "dist" / "index.html"


def build() -> Path:
    html = SRC.read_text(encoding="utf-8")
    stripped, n = re.subn(r"/\*<proto>\*/.*?/\*</proto>\*/", "const P=null;", html, flags=re.S)
    if n != 1:
        sys.exit(f"ожидался ровно один блок /*<proto>*/, найдено {n}")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(stripped, encoding="utf-8")
    return OUT


if __name__ == "__main__":
    out = build()
    print(f"{out.relative_to(ROOT)}: {out.stat().st_size // 1024} КБ, промпты вырезаны")
