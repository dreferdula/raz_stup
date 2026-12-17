-- Ступени — схема базы данных (PostgreSQL 16)
-- Этап 3 «Архитектура и техническое проектирование»
-- Все таблицы с данными пользователя удаляются каскадом вместе с пользователем (GDPR: право на удаление).

CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid()

-- ---------- перечисления ----------
CREATE TYPE difficulty   AS ENUM ('easy', 'mid', 'hard');
CREATE TYPE goal_status  AS ENUM ('active', 'done', 'archived');
CREATE TYPE tier         AS ENUM ('free', 'pro');
CREATE TYPE profile_kind AS ENUM ('strengths', 'weaknesses', 'hard', 'easy', 'unfinished', 'style', 'motivators', 'blockers');
CREATE TYPE item_source  AS ENUM ('interview', 'manual', 'detector');
CREATE TYPE chat_role    AS ENUM ('user', 'assistant');
CREATE TYPE ai_agent     AS ENUM ('strategist', 'planner', 'decomposer', 'assistant', 'profiler', 'interviewer');

-- ---------- пользователи и вход ----------
CREATE TABLE users (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email        text UNIQUE,
    telegram_id  bigint UNIQUE,
    display_name text,
    tz           text NOT NULL DEFAULT 'Europe/Berlin',
    tier         tier NOT NULL DEFAULT 'free',
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_has_login CHECK (email IS NOT NULL OR telegram_id IS NOT NULL)
);

-- одноразовые ссылки для входа по email (пароли не храним)
CREATE TABLE login_tokens (
    token_hash  text PRIMARY KEY,                 -- храним только хеш токена
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL,
    used_at     timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_tokens_user_idx ON login_tokens (user_id, created_at);

-- сессии после входа: в cookie лежит случайный токен, здесь — только его хеш
CREATE TABLE sessions (
    token_hash  text PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_user_idx ON sessions (user_id);

-- ---------- профиль ----------
CREATE TABLE profiles (
    user_id     uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    summary     text NOT NULL DEFAULT '',
    about_text  text NOT NULL DEFAULT '' CHECK (length(about_text) <= 4000),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- пункты профиля: сильные/слабые стороны и т. д.
CREATE TABLE profile_items (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        profile_kind NOT NULL,
    text        text NOT NULL CHECK (length(text) BETWEEN 1 AND 80),
    source      item_source NOT NULL DEFAULT 'interview',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, kind, text)
);

-- ответы на интервью из 12 вопросов
CREATE TABLE interview_answers (
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question_no  smallint NOT NULL CHECK (question_no BETWEEN 1 AND 12),
    answer       text NOT NULL DEFAULT '' CHECK (length(answer) <= 1500),
    followup_q   text,
    followup_a   text,
    clarity      smallint CHECK (clarity BETWEEN 0 AND 100),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, question_no)
);

-- ---------- цели, стратегии, план ----------
CREATE TABLE goals (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title         text NOT NULL CHECK (length(title) BETWEEN 8 AND 400),
    weeks         smallint NOT NULL CHECK (weeks BETWEEN 1 AND 104),
    hours_per_day numeric(4,2) NOT NULL CHECK (hours_per_day > 0 AND hours_per_day <= 12),
    level         text NOT NULL,
    hard_text     text NOT NULL DEFAULT '',
    days_off      smallint[] NOT NULL DEFAULT '{}',   -- 0 = вс … 6 = сб
    warning       text NOT NULL DEFAULT '',
    plan_summary  text NOT NULL DEFAULT '',
    chosen_strategy_id uuid,                          -- FK добавляется ниже
    status        goal_status NOT NULL DEFAULT 'active',
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT days_off_valid CHECK (days_off <@ ARRAY[0,1,2,3,4,5,6]::smallint[] AND cardinality(days_off) < 7)
);
CREATE INDEX goals_user_idx ON goals (user_id, status);

CREATE TABLE strategies (
    id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    goal_id   uuid NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    position  smallint NOT NULL,
    name      text NOT NULL,
    idea      text NOT NULL DEFAULT '',
    stages    text[] NOT NULL DEFAULT '{}',          -- схема этапов стратегии
    weeks     smallint NOT NULL CHECK (weeks BETWEEN 1 AND 104),
    load      smallint NOT NULL CHECK (load BETWEEN 1 AND 3),
    score     smallint NOT NULL CHECK (score BETWEEN 1 AND 10),
    fit       text NOT NULL DEFAULT '',
    risk      text NOT NULL DEFAULT '',
    why       text NOT NULL DEFAULT '',
    personal  text NOT NULL DEFAULT '',
    UNIQUE (goal_id, position)
);
ALTER TABLE goals ADD CONSTRAINT goals_chosen_fk
    FOREIGN KEY (chosen_strategy_id) REFERENCES strategies(id) ON DELETE SET NULL;

CREATE TABLE stages (
    id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    goal_id   uuid NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    position  smallint NOT NULL,
    title     text NOT NULL,
    result    text NOT NULL DEFAULT '',
    UNIQUE (goal_id, position)
);

-- задачи и подзадачи (parent_id) в одной таблице
CREATE TABLE tasks (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    stage_id      uuid NOT NULL REFERENCES stages(id) ON DELETE CASCADE,
    parent_id     uuid REFERENCES tasks(id) ON DELETE CASCADE,
    position      smallint NOT NULL,
    title         text NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
    minutes       smallint NOT NULL CHECK (minutes BETWEEN 5 AND 240),
    impact        smallint NOT NULL CHECK (impact BETWEEN 1 AND 10),
    impact_why    text NOT NULL DEFAULT '',
    difficulty    difficulty NOT NULL DEFAULT 'mid',   -- оценка ИИ
    my_difficulty difficulty,                          -- оценка человека
    priority      smallint NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 3),
    why           text NOT NULL DEFAULT '',
    done_criteria text NOT NULL DEFAULT '',
    personal      text NOT NULL DEFAULT '',
    trains        text,                                -- какую слабую сторону прокачивает
    uses          text,                                -- на какую сильную опирается
    repeat_total  smallint NOT NULL DEFAULT 0 CHECK (repeat_total BETWEEN 0 AND 60),
    repeat_gap    smallint NOT NULL DEFAULT 7 CHECK (repeat_gap BETWEEN 1 AND 14),
    atomic        boolean NOT NULL DEFAULT false,
    tip           text,
    if_then       text NOT NULL DEFAULT '',            -- план «когда — то» для шага
    icon          text NOT NULL DEFAULT '',            -- пиктограмма шага в видеогайде
    say           text NOT NULL DEFAULT '',            -- текст озвучки шага
    branches      jsonb NOT NULL DEFAULT '[]',         -- развилки: [{"label": "Ответили", "to": "<id шага>"}]
    step_format   text CHECK (step_format IN ('checklist', 'flow', 'map')),  -- формат шагов у задачи-родителя
    step_format_why text NOT NULL DEFAULT '',
    mind_map      jsonb,                               -- карта темы: {"center", "branches": [{"title", "items"}]}
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT subtask_not_repeat CHECK (parent_id IS NULL OR repeat_total = 0)
);
CREATE INDEX tasks_stage_idx  ON tasks (stage_id, position);
CREATE INDEX tasks_parent_idx ON tasks (parent_id) WHERE parent_id IS NOT NULL;

-- ---------- журнал действий ----------
-- что было запланировано на день (снимок расписания)
CREATE TABLE planned_items (
    goal_id      uuid NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    day          date NOT NULL,
    task_id      uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    instance_no  smallint NOT NULL DEFAULT 0,          -- номер повтора для регулярных задач
    PRIMARY KEY (goal_id, day, task_id, instance_no)
);

-- выполнения задач: из них считаются отметки, опыт, серии и закономерности
CREATE TABLE task_completions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id      uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    instance_no  smallint NOT NULL DEFAULT 0,
    done_on      date NOT NULL,
    was_planned  boolean NOT NULL DEFAULT false,       -- сделано в запланированный день
    xp           smallint NOT NULL CHECK (xp >= 0),
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (task_id, instance_no)
);
CREATE INDEX completions_day_idx ON task_completions (done_on);

-- переносы = запланировано на прошедший день, но не сделано в этот день или раньше
CREATE VIEW slips AS
SELECT p.goal_id, p.day, p.task_id, p.instance_no
FROM planned_items p
LEFT JOIN task_completions c
       ON c.task_id = p.task_id AND c.instance_no = p.instance_no AND c.done_on <= p.day
WHERE p.day < current_date AND c.id IS NULL;

-- ---------- чат с помощником ----------
CREATE TABLE chat_messages (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    goal_id      uuid NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    role         chat_role NOT NULL,
    text         text NOT NULL CHECK (length(text) <= 800),
    ops_applied  smallint NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX chat_goal_idx ON chat_messages (goal_id, created_at);

-- ---------- игра: опыт, достижения, предупреждения ----------
CREATE TABLE game_state (
    user_id    uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    xp         integer NOT NULL DEFAULT 0 CHECK (xp >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE achievements (
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code       text NOT NULL,                          -- например streak7, stage-<id>, grow-<слабая сторона>-3
    xp         smallint NOT NULL DEFAULT 0,
    earned_on  date NOT NULL DEFAULT current_date,
    PRIMARY KEY (user_id, code)
);

CREATE TABLE alerts (
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code         text NOT NULL,                        -- например stuck-<task>-2, slip7-<неделя>
    shown_on     date NOT NULL DEFAULT current_date,
    action_taken text,                                 -- split / profile / dismissed …
    PRIMARY KEY (user_id, code)
);

-- ---------- запросы к ИИ: стоимость, скорость, лимиты ----------
CREATE TABLE ai_requests (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id        uuid REFERENCES users(id) ON DELETE SET NULL,
    agent          ai_agent NOT NULL,
    model          text NOT NULL,
    input_tokens   integer NOT NULL DEFAULT 0,
    output_tokens  integer NOT NULL DEFAULT 0,
    latency_ms     integer NOT NULL DEFAULT 0,
    parsed_ok      boolean NOT NULL,                   -- удалось ли разобрать JSON
    retried        boolean NOT NULL DEFAULT false,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_requests_user_day_idx ON ai_requests (user_id, created_at);

-- ---------- обратная связь из приложения ----------
CREATE TABLE feedback (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('bug', 'idea', 'other')),
    text        text NOT NULL CHECK (length(text) BETWEEN 1 AND 2000),
    emailed     boolean NOT NULL DEFAULT false,               -- ушло ли письмо автору
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX feedback_user_idx ON feedback (user_id, created_at);

-- ---------- подписка ----------
CREATE TABLE subscriptions (
    user_id            uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    provider           text NOT NULL,                  -- платёжный провайдер
    provider_ref       text NOT NULL UNIQUE,
    status             text NOT NULL CHECK (status IN ('active', 'past_due', 'canceled')),
    current_period_end timestamptz NOT NULL
);
