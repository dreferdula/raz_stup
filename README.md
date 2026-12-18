# Ступени

[![CI](https://github.com/dreferdula/raz_stup/actions/workflows/ci.yml/badge.svg)](https://github.com/dreferdula/raz_stup/actions/workflows/ci.yml)

ИИ-сервис, который превращает большую цель в стратегию, этапы и план задач на каждый день.
Учитывает сильные и слабые стороны человека и незаметно прокачивает слабые прямо в работе.

Автор: Улановский Андрей Александрович, группа 15.27Д-ИСТ05/25б.
Творческое задание по дисциплине «Промт-инжиниринг», раздел «Генерация кода».

## Что умеет

- 3–4 стратегии под цель с оценкой, нагрузкой и рисками, выбор одной из них.
- План: этапы → задачи → подзадачи, с минутами, сложностью и критерием готовности.
- Детерминированный планировщик по дням: задачи строго в порядке плана, часы в день, выходные, не больше одной сложной задачи в день.
- Помощник в чате, который меняет план командами (операциями), а не текстом.
- Интервью из 12 вопросов → профиль: сильные и слабые стороны, что даётся тяжело, мотиваторы.
- Предупреждения «!» о переносах и избегании сложного, достижения и уровни.

## Архитектура

Шесть ИИ-агентов с жёстким JSON-форматом ответа: Стратег, Планировщик, Декомпозитор,
Помощник, Профайлер, Интервьюер. Принцип: **ИИ решает что делать, код решает когда**.

| Слой | Технология |
|---|---|
| Интерфейс | HTML/CSS/JS, один файл (`frontend/index.html`) |
| Сервер | Python 3.12, FastAPI, Pydantic, SQLAlchemy Core, psycopg 3 |
| ИИ | Claude API: Sonnet 5.5 для стратегий, Haiku 5.5 для мелких запросов |
| База | PostgreSQL 16, миграции Alembic (`db/schema.sql`) |
| Тесты | pytest, Playwright, Locust |
| Поставка | Docker, docker-compose, GitHub Actions (CI и CD в ghcr.io); бэкапы, логи, Sentry |

## Запуск целиком на своём компьютере (macOS)

Одной командой — ставит PostgreSQL 16 и Python 3.12, создаёт базу, откроет `.env` для ключей и запустит сервер.
Повторный запуск той же командой только обновляет таблицы и интерфейс:

```bash
git clone https://github.com/dreferdula/raz_stup.git && cd raz_stup
bash tools/mac_start.sh
```

То же вручную:

```bash
brew install postgresql@16 && brew services start postgresql@16
createdb stupeni

cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example .env        # заполни DATABASE_URL, ANTHROPIC_API_KEY, RESEND_API_KEY
alembic upgrade head           # создать таблицы
python ../tools/build_frontend.py
uvicorn app.main:app --reload  # открой http://localhost:8000
```

Для `DATABASE_URL` на Mac обычно подходит `postgresql+psycopg://localhost/stupeni`.
Без `RESEND_API_KEY` в режиме `ENVIRONMENT=dev` письмо со ссылкой для входа печатается в терминал.

## Готовая версия из реестра (CD)

После каждого зелёного CI в `main` workflow `CD` публикует образ в GitHub Container Registry —
`ghcr.io/dreferdula/raz_stup:latest` и версии вида `2026.12.17-42`. Запустить без сборки:

```bash
STUPENI_IMAGE=ghcr.io/dreferdula/raz_stup:latest docker compose up -d --no-build
```

Подробнее, включая откат на версию, — [docs/runbook.md](docs/runbook.md).

## Запуск в Docker

```bash
cp .env.example .env     # заполни ANTHROPIC_API_KEY и RESEND_API_KEY
docker compose up -d     # сервер + PostgreSQL, миграции накатываются при старте
open http://localhost:8000
```

Образ: `python:3.12-slim`, запуск не от root, healthcheck на `/health`, в образе только серверная
версия интерфейса без промптов. Порт базы наружу не открыт. Остановить: `docker compose down`
(данные остаются в томе `pgdata`; `down -v` удаляет и их).

## Два режима интерфейса

`frontend/index.html` — один файл на два режима:

- **на сервере «Ступеней»** (страница видит `/health`) — вход по почте, ИИ, хранение, отметки и игра идут через API;
- **на claude.ai** — прототип: ИИ и хранилище платформы claude.ai, промпты в коде страницы.

Сервер отдаёт собранную версию `frontend/dist/index.html` (`tools/build_frontend.py`), из которой промпты
вырезаны: в браузер они не попадают. Демо-план в обоих режимах локальный.

## Структура

```
frontend/   интерфейс: один файл, работает и через сервер, и как прототип на claude.ai
backend/    сервер на FastAPI: API, 6 ИИ-агентов, планировщик, игра, вход по почте
db/         схема PostgreSQL и проверочный скрипт
docs/       бэклог, процесс разработки
tools/      сборка интерфейса, бэклог, сквозная проверка в браузере (e2e_server.py + e2e_flow.py)
```

Структура сервера:

```
backend/
  app/
    main.py        создание приложения, роутеры, обработчики ошибок, отдача интерфейса
    config.py      настройки из .env
    db.py          подключение к PostgreSQL
    api/           эндпоинты: auth, goals, plan, profile (вместе с интервью), game, health
    ai/            клиент Claude API, промпты 6 агентов (ai/prompts/*.md), разбор JSON,
                   схемы ответов (Pydantic), повтор, журнал ai_requests, дневной лимит
    services/      логика без ИИ: планировщик по дням, опыт и детекторы «!», отправка писем
    repo/          запросы к базе на SQL (схема — db/schema.sql)
  migrations/      миграции Alembic (0001–0004)
  tests/           225 тестов (`pytest -m db` — те, что на PostgreSQL)
```

Веха M1 закрыта: промпты, планировщик и игровая логика перенесены на сервер,
интерфейс ходит в его API. Прототип на claude.ai продолжает работать как раньше.

## Проверка схемы БД

```bash
createdb stupeni
psql -d stupeni -f db/schema.sql
psql -d stupeni -f db/test_schema.sql   # тестовые данные и проверки ограничений
```

## Секреты

Ключи Claude API и Resend хранятся только в `.env` на сервере и в GitHub Secrets.
В репозиторий они не попадают: `.env` в `.gitignore`, шаблон — `.env.example`.

## Документация

| Документ | Для кого |
|---|---|
| [docs/user-guide.md](docs/user-guide.md) | Пользователь: как пользоваться приложением |
| [docs/runbook.md](docs/runbook.md) | Тот, кто держит сервер: запуск, обновление, откат, бэкапы, логи, что делать при сбоях |
| `/docs` на сервере | Разработчик: описание API (OpenAPI, Swagger) |
| [docs/workflow.md](docs/workflow.md) | Процесс разработки: ветки, PR, CI |
| [docs/security.md](docs/security.md) | Проверка безопасности по OWASP |
| [docs/load-test.md](docs/load-test.md) | Нагрузочный тест |
| [docs/usability-test.md](docs/usability-test.md) | Юзабилити-тест: задания и анкета |

## Статус

| Этап | Статус |
|---|---|
| 1. Идея и анализ | готово |
| 2. Требования и проектирование | готово |
| 3. Архитектура, стек, БД | готово |
| 4. Планирование | готово, работа идёт по доске |
| 5. Разработка | готово |
| 6. QA | автоматическая часть готова; юзабилити-тест — впереди |
| 7. CI | готово: 6 обязательных проверок для `main`, включая безопасность (gitleaks, pip-audit); Dependabot |
| 8. CD | готово: проверенный образ в ghcr.io после каждого зелёного CI |
| 9. DevOps | Docker, бэкапы, логи и мониторинг готовы |
| 10. Эксплуатация | runbook и инструкция пользователя готовы |

Доска: [GitHub Projects «Ступени — разработка»](https://github.com/users/dreferdula/projects/1).
Процесс разработки: [docs/workflow.md](docs/workflow.md). Бэклог: [docs/backlog.md](docs/backlog.md).
