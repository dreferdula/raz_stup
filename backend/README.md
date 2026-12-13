# Сервер «Ступеней»

FastAPI + PostgreSQL 16 + Alembic. Python 3.12+.

## Запуск на своём компьютере

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example .env          # заполни DATABASE_URL
alembic upgrade head             # создать таблицы
uvicorn app.main:app --reload    # http://localhost:8000/docs
```

## Эндпоинты

| Адрес | Что отвечает |
|---|---|
| `GET /health` | процесс жив, версия; базу не проверяет |
| `GET /ready` | база доступна → 200, иначе 503 |
| `GET /docs` | интерактивная документация API |

## Тесты

```bash
pytest                                            # без базы: тесты с PostgreSQL пропускаются
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/stupeni_test pytest
```

Тестовая база должна быть пустой: тесты сами накатывают и откатывают схему.

## Миграции

Первая миграция `0001` берёт схему из `db/schema.sql` в корне репозитория,
поэтому схема существует в одном экземпляре. Следующие изменения — новые файлы
в `migrations/versions/`.

## Слой ИИ (`app/ai/`)

| Файл | Что делает |
|---|---|
| `llm.py` | `AnthropicLLM` — вызов Claude API; `FakeLLM` — заглушка для тестов без ключа |
| `jsonparse.py` | достаёт JSON из ответа модели, даже обёрнутый в ``` или с фразой вокруг |
| `service.py` | `AIService.run()`: выбор модели, проверка ответа Pydantic-схемой, один повтор с показом ошибки, запись в `ai_requests` |
| `deps.py` | зависимость FastAPI для эндпоинтов |

Модели: на тарифе Pro Стратег, Планировщик и Профайлер работают на `MODEL_MAIN`, остальные агенты — на `MODEL_FAST`.
На бесплатном тарифе все агенты работают на `MODEL_FAST`.

Сбои превращаются в понятные ответы API: модель недоступна → 503, модель дважды ответила некорректно → 502.
Технические детали ошибки клиенту не отдаются.
