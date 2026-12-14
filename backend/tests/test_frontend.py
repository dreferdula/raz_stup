"""Интерфейс: JavaScript без синтаксических ошибок, серверная сборка без промптов, сервер отдаёт страницу."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build_frontend  # noqa: E402

from app.main import create_app  # noqa: E402

CHECK_JS = """
const h=require('fs').readFileSync(process.argv[1],'utf8');
const code=[...h.matchAll(/<script[^>]*>([\\s\\S]*?)<\\/script>/g)].map(m=>m[1]).join('\\n;\\n');
new Function(code);
"""


@pytest.fixture(scope="module")
def built():
    return build_frontend.build()


@pytest.mark.skipif(not shutil.which("node"), reason="нужен Node.js")
@pytest.mark.parametrize("which", ["source", "built"])
def test_javascript_parses(which, built):
    path = built if which == "built" else build_frontend.SRC
    subprocess.run(["node", "-e", CHECK_JS, str(path)], check=True, capture_output=True)


def test_built_page_has_no_prompts(built):
    html = built.read_text(encoding="utf-8")
    assert "const P=null;" in html and "/*<proto>*/" not in html
    for words in ("Ты — опытный стратег", "Ты — планировщик проектов", "Ответ человека:"):
        assert words not in html
    assert "Ты — опытный стратег" in build_frontend.SRC.read_text(encoding="utf-8")  # прототип для claude.ai цел


def test_server_serves_built_page(built, settings_env):
    settings_env(FRONTEND_DIR=str(ROOT / "frontend"))
    r = TestClient(create_app()).get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "const P=null;" in r.text and r.headers["cache-control"] == "no-cache"
    assert TestClient(create_app()).get("/favicon.ico").status_code == 204
