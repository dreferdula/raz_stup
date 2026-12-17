#!/usr/bin/env bash
# Запуск «Ступеней» на Mac без Docker — одна команда и для первого раза, и для следующих:
#   bash tools/mac_start.sh
# Первый раз ставит PostgreSQL 16 и Python 3.12 через Homebrew, создаёт базу и окружение,
# открывает .env для ключей. Дальше только обновляет таблицы и интерфейс и запускает сервер.
# Остановить сервер: Ctrl+C. Ключи вписываются только в backend/.env и никуда не отправляются.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PG_BIN="/opt/homebrew/opt/postgresql@16/bin"
step() { printf '\n\033[1m▶ %s\033[0m\n' "$1"; }
ok() { printf '  ✅ %s\n' "$1"; }
fail() { printf '\n  ❌ %s\n' "$1"; exit 1; }

[ "$(uname)" = "Darwin" ] || fail "Скрипт для macOS. На Linux и в Docker — README, раздел «Запуск в Docker»."

step "1/8 Homebrew"
if ! command -v brew >/dev/null 2>&1; then
  [ -x /opt/homebrew/bin/brew ] || {
    echo "  Homebrew не найден — ставлю. Он попросит пароль от Mac (это пароль системы, не наш)."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  }
  eval "$(/opt/homebrew/bin/brew shellenv)"
  # shellcheck disable=SC2016  # строка пишется в ~/.zprofile как есть
  grep -q 'brew shellenv' ~/.zprofile 2>/dev/null || echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
fi
ok "$(brew --version | head -1)"

step "2/8 PostgreSQL 16"
brew list postgresql@16 >/dev/null 2>&1 || brew install postgresql@16
export PATH="$PG_BIN:$PATH"
grep -q 'postgresql@16/bin' ~/.zshrc 2>/dev/null || echo "export PATH=\"$PG_BIN:\$PATH\"" >> ~/.zshrc
brew services start postgresql@16 >/dev/null
for _ in $(seq 1 20); do pg_isready -q && break; sleep 1; done
pg_isready -q || fail "PostgreSQL не запустился. Попробуйте: brew services restart postgresql@16"
grep -qw stupeni <<<"$(psql -lqt | cut -d'|' -f1)" || createdb stupeni
ok "$(psql --version), база stupeni есть"

step "3/8 Python 3.12"
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
PY="$(brew --prefix python@3.12)/bin/python3.12"
ok "$("$PY" --version)"

cd "$ROOT/backend"

step "4/8 Окружение Python"
[ -d .venv ] || "$PY" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -e .
ok "зависимости установлены"

step "5/8 Ключи (backend/.env)"
if [ ! -f .env ]; then
  cp ../.env.example .env
  sed -i '' -E \
    -e 's|^DATABASE_URL=.*|DATABASE_URL=postgresql+psycopg://localhost/stupeni|' \
    -e 's|^ENVIRONMENT=.*|ENVIRONMENT=dev|' \
    -e 's|^LOG_FORMAT=.*|LOG_FORMAT=text|' .env
  echo "  Создан backend/.env. Сейчас он откроется в TextEdit."
  echo "  Впишите после знака «=»: ANTHROPIC_API_KEY, RESEND_API_KEY и FEEDBACK_TO (почта из Resend)."
  echo "  Сохраните (⌘S), закройте файл и вернитесь сюда."
  open -e .env
  read -r -p "  Нажмите Enter, когда сохраните… " _
fi
grep -qE '^ANTHROPIC_API_KEY=.+' .env || fail "В backend/.env пустой ANTHROPIC_API_KEY. Откройте: open -e backend/.env"
grep -qE '^DATABASE_URL=.*@db:' .env && fail "В backend/.env DATABASE_URL указывает на Docker (db:5432). Замените на postgresql+psycopg://localhost/stupeni"
grep -qE '^RESEND_API_KEY=.+' .env || echo "  ⚠️  RESEND_API_KEY пустой: письмо со ссылкой для входа будет печататься в этом окне, а не приходить на почту."
git -C "$ROOT" check-ignore -q backend/.env || fail "backend/.env не в .gitignore — остановитесь и напишите разработчику, ключи могут попасть в git."
ok "ключи на месте, файл не попадёт в git"

step "6/8 Таблицы базы"
out="$(alembic upgrade head 2>&1)" || { echo "$out" | tail -20; fail "Миграции не прошли (вывод выше)."; }
echo "$out" | grep 'Running upgrade' || true
ok "миграция $(alembic current 2>/dev/null | awk '{print $1}' | tail -1)"

step "7/8 Интерфейс"
python ../tools/build_frontend.py

step "8/8 Сервер"
PORT="${PORT:-8000}"
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  fail "Порт $PORT занят. Запустите так: PORT=8001 bash tools/mac_start.sh и укажите в .env APP_URL=http://localhost:8001"
fi
echo "  Откройте http://localhost:$PORT в Chrome. Остановить сервер — Ctrl+C."
echo "  Отчёт по ИИ — во втором окне: cd \"$ROOT/backend\" && source .venv/bin/activate && python -m app.ai_report --days 1"
exec uvicorn app.main:app --no-access-log --port "$PORT"
