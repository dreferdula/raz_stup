# Запуск: E2E_XSS=1 python tools/e2e_server.py 8090 (DATABASE_URL, ENVIRONMENT=test, APP_URL=http://127.0.0.1:8090),
# другой порт — через E2E_BASE и APP_URL,
# потом python tools/e2e_xss.py. Код выхода 1, если хоть одна строка от ИИ или от человека выполнилась как HTML.
"""Проверка XSS (задача #16): «ИИ» в каждую строку ответа подмешивает <img onerror> и <svg onload>.

Интерфейс показывает стратегии, план, шаги, ответ помощника и профиль. Если где-то текст вставлен как HTML,
обработчик выполнится и выставит window.__xss. Цель вводится тоже с HTML — проверяется и ввод человека.
"""
import asyncio
import json
import os
import time
import urllib.request

from playwright.async_api import async_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8090")
EMAIL = f"xss{int(time.time())}@example.com"
TAG = '<img src=x onerror="window.__xss=(window.__xss||0)+1">'


def mail():
    return json.loads(urllib.request.urlopen(BASE + "/__test/mail").read())


async def close_pops(pg):
    for _ in range(6):
        if await pg.locator("#pop [data-act=popClose]").count():
            await pg.locator("#pop [data-act=popClose]").first.click()
            await pg.wait_for_timeout(120)


async def main() -> int:
    fails = []

    def ok(cond, msg):
        print(("OK  " if cond else "FAIL") + " " + msg)
        if not cond:
            fails.append(msg)

    async def fired(pg, where):
        n = await pg.evaluate("window.__xss || 0")
        live = await pg.evaluate("document.querySelectorAll('img[onerror], svg[onload]').length")
        ok(n == 0 and live == 0, f"{where}: обработчиков выполнено {n}, живых опасных тегов {live}")

    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                                    args=["--no-sandbox"])
        pg = await (await b.new_context(viewport={"width": 1440, "height": 950})).new_page()
        await pg.goto(BASE)
        await pg.fill("#lgEmail", EMAIL)
        await pg.click("#lgGo")
        await pg.wait_for_timeout(500)
        await pg.goto(mail()["link"])
        await pg.wait_for_timeout(1200)

        await pg.fill("#gGoal", TAG + "Найти первых 5 клиентов")
        await pg.click("#gGo")
        await pg.wait_for_selector("[data-act=choose]", timeout=15000)  # стратегии пишутся потоком
        await pg.wait_for_timeout(300)
        ok(await pg.locator("[data-act=choose]").count() == 3, "стратегии показаны")
        await fired(pg, "цель и стратегии")

        await pg.locator("[data-act=choose]").first.click()
        await pg.wait_for_selector("#planView .tt", timeout=15000)  # план пишется потоком
        await pg.wait_for_timeout(300)
        await close_pops(pg)
        ok(await pg.locator("#planView .tt").count() >= 4, "план показан")
        await fired(pg, "план")

        await pg.locator("#planView [data-act=tick]").first.click()
        await pg.wait_for_timeout(1500)
        await fired(pg, "отметка и окно достижения")
        await close_pops(pg)

        await pg.locator("#planView .tt", has_text="Найти клиентов среди знакомых").click()
        await pg.wait_for_timeout(200)
        await pg.locator("[data-act=split]").first.click()
        await pg.wait_for_timeout(1500)
        ok(await pg.locator(".sflow .fn").count() == 4, "шаги показаны")
        await fired(pg, "шаги и видеогайд")

        await pg.click("[data-act=aside][data-v=chat]")
        await pg.fill("#chatIn", TAG + "сделай созвон полегче")
        await pg.press("#chatIn", "Enter")
        await pg.wait_for_timeout(1500)
        await fired(pg, "чат с помощником")

        await pg.click("[data-act=profile]")
        await pg.wait_for_timeout(800)
        await fired(pg, "профиль")

        await pg.screenshot(path="shots/e2e_xss.png")
        await b.close()
    return len(fails)


if __name__ == "__main__":
    os.makedirs("shots", exist_ok=True)
    raise SystemExit(1 if asyncio.run(main()) else 0)
