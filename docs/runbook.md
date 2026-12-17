# Runbook «Ступеней»

Что делать, когда приложение нужно запустить, обновить, откатить, восстановить или понять, что с ним не так.
Команды — для сервера с `docker compose` (корень репозитория). Локальный запуск без Docker — в README.

## 1. Запуск с нуля

```bash
git clone https://github.com/dreferdula/raz_stup.git && cd raz_stup
cp .env.example .env          # заполнить ключи (раздел 7), ENVIRONMENT=production
docker compose up -d --build  # db + app + backup; миграции накатываются при старте app
```

Проверка:

```bash
curl -s localhost:8000/health   # {"status":"ok", ...}       — процесс жив
curl -s localhost:8000/ready    # {"status":"ok","db":"ok"}  — есть связь с базой
docker compose ps               # app и db — healthy, backup — running
```

Описание API — `/docs` (Swagger) и `/redoc`.

## 1а. Установка готовой версии (без сборки)

Каждый зелёный CI в `main` публикует проверенный образ в GitHub Container Registry (workflow `CD`):

| Тег | Что это |
|---|---|
| `ghcr.io/dreferdula/raz_stup:latest` | последняя проверенная версия |
| `ghcr.io/dreferdula/raz_stup:2026.12.17-42` | версия по дате и номеру сборки — для отката |
| `ghcr.io/dreferdula/raz_stup:sha-1a2b3c4` | точный коммит |

Образ собран под amd64 и arm64 (в том числе Mac на Apple Silicon). Список версий — на странице репозитория,
раздел Packages. Какая версия запущена, показывает `/health` (поле `version`).

```bash
export STUPENI_IMAGE=ghcr.io/dreferdula/raz_stup:latest
docker compose pull app
docker compose up -d --no-build
curl -s localhost:8000/health        # "version": "2026.12.17-42"
```

**Откат** на предыдущую версию — то же самое с её тегом (миграции — см. раздел 3):

```bash
export STUPENI_IMAGE=ghcr.io/dreferdula/raz_stup:2026.12.16-37
docker compose pull app && docker compose up -d --no-build
```

## 2. Обновление

```bash
git pull
docker compose up -d --build app   # пересобрать и перезапустить только сервер
docker compose logs -f app         # убедиться, что миграции прошли и сервер поднялся
```

В `main` код попадает только через PR с зелёным CI, поэтому обновляться можно с любого коммита `main`.
Перед обновлением, которое добавляет миграцию, сделайте внеплановую копию базы (раздел 4).

## 3. Откат

**Код без новых миграций** — вернуть предыдущий коммит и пересобрать:

```bash
git log --oneline -5               # найти коммит, на котором всё работало
git checkout <коммит>
docker compose up -d --build app
```

**Код с новой миграцией.** Сначала откатить схему, пока работает новый код (в нём есть описание отката), потом код:

```bash
docker compose exec app alembic current          # например 0004
docker compose exec app alembic downgrade -1     # на одну миграцию назад
git checkout <коммит> && docker compose up -d --build app
```

Если откат миграции удаляет таблицу (`0004` удаляет `feedback`), её данные пропадут. Когда данные важны,
вместо отката миграции восстановите копию базы, снятую до обновления (раздел 4).

## 4. Бэкапы и восстановление

Сервис `backup` снимает копию сразу после старта и дальше каждые 24 часа (`BACKUP_INTERVAL_HOURS`).
Хранятся 7 последних (`BACKUP_KEEP`), в папке `./backups` на сервере.

```bash
ls -lh backups/                                  # какие копии есть
docker compose exec backup backup.sh             # внеплановая копия прямо сейчас
docker compose logs backup | tail                # «backup ok: …» или «backup FAILED»
```

**Восстановление:**

```bash
docker compose stop app                                         # 1. остановить сервер, чтобы никто не писал в базу
docker compose exec backup backup.sh                            # 2. на всякий случай снять копию текущего состояния
docker compose exec backup restore.sh latest                    # 3а. самая свежая копия
docker compose exec backup restore.sh stupeni-20261216-030000.dump   # 3б. или конкретная
docker compose start app                                        # 4. запустить сервер
curl -s localhost:8000/ready                                    # 5. проверить
```

Восстановление идёт одной транзакцией: если файл повреждён или что-то пошло не так, база остаётся как была.
Сценарий «данные → копия → удаление → восстановление → данные на месте» проверяется в CI на каждом PR.

**Ограничение:** копии лежат на том же сервере. Раз в неделю скачивайте свежую копию к себе
(`scp сервер:raz_stup/backups/<файл> .`), пока не настроено копирование во внешнее хранилище.

## 5. Логи и мониторинг

```bash
docker compose logs -f app                                   # все логи сервера, по строке JSON
docker compose logs app | grep '"status": 5'                 # ответы с ошибкой сервера
docker compose logs app | grep '"msg": "ai_request"'         # каждый запрос к ИИ: агент, модель, время, токены
```

В логах нет параметров запросов, тел, cookie, почты и текстов целей — их не нужно вычищать перед тем,
как показать лог кому-то.

**Ошибки** приходят в Sentry, если в `.env` задан `SENTRY_DSN`. Личные данные туда не отправляются.

**Отчёт по ИИ** — время ответа, токены, неразобранные ответы, стоимость:

```bash
docker compose exec app python -m app.ai_report --days 7
docker compose exec app python -m app.ai_report --days 30 --price claude-haiku-5-5=<вход>:<выход> --price claude-sonnet-5-5=<вход>:<выход>
```

Цены — в долларах за миллион токенов по прайсу Anthropic. Строки с «!» нарушают нефункциональные требования
(p95 времени ответа выше лимита агента или неразобранных ответов 2% и больше).

## 6. Что делать, если…

| Симптом | Где смотреть | Что делать |
|---|---|---|
| `/health` не отвечает | `docker compose ps`, `docker compose logs app` | `docker compose up -d app`; если падает при старте — смотреть ошибку миграции в логе |
| `/ready` → `"db": "error"` | `docker compose logs db` | `docker compose up -d db`; проверить место на диске (`df -h`) |
| ИИ отвечает «недоступен» (503) у всех | лог `ai_request`, консоль Anthropic | Проверить баланс и лимит расходов в консоли Anthropic, ключ в `.env`; после смены ключа `docker compose up -d app` |
| Много неразобранных ответов (отчёт по ИИ, «!») | `python -m app.ai_report --days 1` | Смотреть, какой агент; править его промпт в `backend/app/ai/prompts/` |
| Не приходят письма для входа | Resend → Emails; лог «Resend 4xx» | Проверить `RESEND_API_KEY`, домен в Resend; без своего домена письма уходят только на почту владельца аккаунта |
| Пользователь упёрся в лимит ИИ (429) | — | Ожидаемо: лимит `FREE_AI_REQUESTS_PER_DAY` в сутки, сбрасывается в полночь по UTC |
| `backup FAILED` в логах | `docker compose logs backup` | Проверить `docker compose ps db` и место на диске; снять копию вручную (раздел 4) |
| Сервер отвечает медленно при нормальной нагрузке | `docker compose logs app`, поле `ms` | Если долго висят запросы к ИИ — это время модели; запросы без ИИ дольше 300 мс — смотреть нагрузку на базу |

## 7. Секреты

Хранятся только в `.env` на сервере (в git не попадает) и в GitHub Secrets для автодеплоя.

| Переменная | Где взять | Если утёк |
|---|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com → API Keys | Удалить ключ в консоли, создать новый, вписать в `.env`, `docker compose up -d app` |
| `RESEND_API_KEY` | resend.com → API Keys | То же в Resend |
| `SENTRY_DSN` | sentry.io → проект → Client Keys | Сменить ключ в Sentry |
| `POSTGRES_PASSWORD` | придумать при первом запуске | Сменить пароль в базе (`ALTER USER stupeni PASSWORD …`) и в `.env`, перезапустить app и backup |

В консоли Anthropic должен стоять месячный лимит расходов: он ограничивает ущерб от ошибки в коде или утечки ключа.
