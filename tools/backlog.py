"""Бэклог проекта. Источник для docs/backlog.md и для создания issues на GitHub.

python tools/backlog.py md      -> перегенерировать docs/backlog.md
python tools/backlog.py issues  -> создать метки, вехи и issues через gh (один раз)
"""
import json, subprocess, sys

M = {
    "M1": "M1. Бэкенд MVP",
    "M2": "M2. Качество",
    "M3": "M3. Поставка",
    "M4": "M4. Эксплуатация",
}

# (веха, область, приоритет, размер, название, критерий готовности)
B = [
    ("M1", "backend", "P1", "M", "Каркас FastAPI: структура, конфиг из .env, /health",
     "uvicorn запускается, GET /health отдаёт 200 и версию; ключ API читается только из окружения"),
    ("M1", "db", "P1", "M", "Alembic: первая миграция из db/schema.sql",
     "alembic upgrade head на пустой базе создаёт все 17 таблиц и представление slips"),
    ("M1", "backend", "P1", "M", "Вход по ссылке на email (magic link)",
     "токен хранится только хешем, живёт 15 минут, одноразовый; сессия в httpOnly cookie"),
    ("M1", "ai", "P1", "L", "Сервис ИИ: обёртка Claude API, разбор JSON, повтор, журнал ai_requests",
     "каждый вызов пишет агента, модель, токены, задержку, parsed_ok, retried; битый JSON -> 1 повтор"),
    ("M1", "ai", "P1", "M", "Перенос 6 промптов агентов на сервер",
     "промпты не видны в коде страницы; ответы валидируются Pydantic-схемами с ограничениями"),
    ("M1", "backend", "P1", "M", "API целей: создать, стратегии, выбрать стратегию, удалить",
     "POST /goals, POST /goals/{id}/strategies, POST /goals/{id}/choose, DELETE /goals/{id}"),
    ("M1", "backend", "P1", "M", "API плана: задачи, подзадачи, отметка выполнения, план на день",
     "планировщик работает на сервере, результат совпадает с прототипом на тех же данных"),
    ("M1", "backend", "P1", "M", "API профиля и интервью",
     "12 ответов сохраняются в interview_answers, профиль строится агентом Профайлер"),
    ("M1", "backend", "P2", "M", "Игровая система на сервере: опыт, достижения, предупреждения",
     "детекторы считают по task_completions и slips, каждое окно показывается один раз"),
    ("M1", "frontend", "P1", "M", "Перевод интерфейса с хранилища claude.ai на API сервера",
     "заменены только функции-обёртки вызова ИИ и хранилища, вёрстка не тронута"),
    ("M1", "backend", "P1", "S", "Дневной лимит запросов к ИИ для бесплатного тарифа",
     "после FREE_AI_REQUESTS_PER_DAY ответ 429 с понятным текстом"),
    ("M2", "qa", "P1", "M", "Юнит-тесты: планировщик, разбор JSON, нормализация задач, опыт",
     "pytest, покрытие модулей логики не ниже 80%"),
    ("M2", "qa", "P1", "M", "Интеграционные тесты API с PostgreSQL",
     "тесты поднимают базу в контейнере, ИИ подменён заглушкой; каскадное удаление проверено"),
    ("M2", "qa", "P1", "M", "E2E на Playwright: перенос проверок из прототипа",
     "сценарии цель -> стратегия -> план -> отметка -> достижение проходят на реальном сервере"),
    ("M2", "qa", "P2", "M", "Нагрузочный тест Locust",
     "100 одновременных пользователей, ИИ подменён; p95 для API без ИИ < 300 мс, ошибок < 1%"),
    ("M2", "qa", "P1", "M", "Проверка безопасности",
     "OWASP Top 10 по чек-листу, prompt injection в цели и чате, XSS, доступ к чужим целям -> 404"),
    ("M2", "qa", "P1", "S", "Юзабилити-тест на 3–5 людях",
     "сценарий, запись проблем, оценка SUS; найденные проблемы заведены отдельными задачами"),
    ("M2", "frontend", "P2", "L", "Интерфейс v4 по итогам юзабилити-теста",
     "исправлены проблемы из теста, скриншоты до и после в отчёте"),
    ("M3", "devops", "P1", "S", "Dockerfile для сервера",
     "образ меньше 250 МБ, запуск не от root, healthcheck"),
    ("M3", "devops", "P1", "S", "docker-compose: сервер + PostgreSQL + миграции",
     "docker compose up поднимает рабочее приложение с нуля одной командой"),
    ("M3", "devops", "P1", "M", "CI на GitHub Actions: линтер, юнит, интеграционные, e2e",
     "проверки идут на каждый push и PR, без зелёного CI слить в main нельзя"),
    ("M3", "devops", "P1", "M", "CD: автодеплой после зелёного CI",
     "слияние в main выкатывает новую версию, миграции применяются автоматически"),
    ("M3", "devops", "P2", "S", "Секреты в GitHub Secrets и .env на сервере",
     "ключ API нигде не встречается в репозитории и логах (проверка gitleaks в CI)"),
    ("M4", "devops", "P1", "M", "Мониторинг: Sentry, логи, метрики ИИ",
     "ошибки приходят в Sentry; есть отчёт по токенам, задержке и доле битого JSON из ai_requests"),
    ("M4", "devops", "P1", "S", "Ежедневный бэкап PostgreSQL",
     "pg_dump по расписанию, хранится 7 копий, восстановление проверено руками"),
    ("M4", "frontend", "P2", "S", "Форма обратной связи в приложении",
     "сообщение сохраняется в базе и приходит автору"),
    ("M4", "docs", "P1", "S", "Документация: API (OpenAPI), инструкция пользователя, runbook",
     "/docs открывается, в runbook описаны запуск, откат, восстановление из бэкапа"),
    ("M4", "backend", "P2", "M", "Telegram-бот: план на день и отметка задач",
     "бот присылает план утром, задачу можно отметить кнопкой"),
    ("M1", "backend", "P2", "M", "Подбор видео с YouTube к шагу: «посмотреть, как делают другие»",
     "до 3 роликов с нужным отрезком; YouTube Data API, ключ на сервере, кэш по запросу на 7 дней, "
     "не больше 100 поисков в день"),
    ("M4", "frontend", "P3", "S", "Озвучка гайда на сервере, если в браузере нет русского голоса",
     "гайд звучит одинаково на любом устройстве; аудио кэшируется по тексту шага"),
]

# номера issues на GitHub там, где они разошлись с порядком в списке (номера между ними заняли PR)
ISSUE_NO = {29: 34, 30: 35}

LABELS = {
    "area:backend": "1d76db", "area:frontend": "5319e7", "area:db": "0e8a16", "area:ai": "fbca04",
    "area:qa": "d93f0b", "area:devops": "006b75", "area:docs": "c5def5",
    "P1": "b60205", "P2": "e99695", "P3": "f9d0c4", "S": "ededed", "M": "bfdadc", "L": "7f8c8d",
}

def md():
    out = ["# Бэклог", "",
           "Генерируется из `tools/backlog.py`. Живая доска — GitHub Projects, задачи — Issues.", ""]
    for code, name in M.items():
        items = [b for b in B if b[0] == code]
        out += [f"## {name}", "", "| # | Задача | Область | Приоритет | Размер | Готово, когда |", "|---|---|---|---|---|---|"]
        for b in items:
            out.append(f"| #{ISSUE_NO.get(B.index(b) + 1, B.index(b) + 1)} | {b[4]} | {b[1]} | {b[2]} | {b[3]} | {b[5]} |")
        out.append("")
    sizes = {s: sum(1 for b in B if b[3] == s) for s in "SML"}
    out += [f"Всего задач: {len(B)} (S — {sizes['S']}, M — {sizes['M']}, L — {sizes['L']}); "
            f"P1 — {sum(1 for b in B if b[2]=='P1')}.", ""]
    open("docs/backlog.md", "w").write("\n".join(out))

def gh(*a):
    return subprocess.run(["gh", *a], check=True, capture_output=True, text=True).stdout

def issues(repo):
    for n, c in LABELS.items():
        subprocess.run(["gh", "label", "create", n, "--color", c, "--force", "-R", repo], check=True)
    for name in M.values():
        subprocess.run(["gh", "api", f"repos/{repo}/milestones", "-f", f"title={name}"], capture_output=True)
    ms = {m["title"]: m["number"] for m in json.loads(gh("api", f"repos/{repo}/milestones"))}
    for b in B:
        body = f"**Готово, когда:** {b[5]}\n\nРазмер: {b[3]}. Процесс: docs/workflow.md"
        payload = {"title": b[4], "body": body, "milestone": ms[M[b[0]]],
                   "labels": [f"area:{b[1]}", b[2], b[3]]}
        subprocess.run(["gh", "api", f"repos/{repo}/issues", "--input", "-"],
                       input=json.dumps(payload), check=True, capture_output=True, text=True)

if __name__ == "__main__":
    if sys.argv[1] == "md":
        md()
    else:
        issues(sys.argv[2])
