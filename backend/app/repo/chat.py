"""Чат с помощником: история и применение операций к плану в базе."""

from uuid import UUID

from sqlalchemy import Connection, text

from app.ai.schemas import AddTask, EditTask, Op, RemoveTask, SetDaysOff, SetDifficulty, SetHours, SetPriority


def history(c: Connection, goal_id: UUID, limit: int = 40) -> list[dict]:
    rows = c.execute(
        text(
            "SELECT id, role::text AS role, text, ops_applied, created_at FROM chat_messages WHERE goal_id = :g "
            "ORDER BY id DESC LIMIT :n"
        ),
        {"g": goal_id, "n": limit},
    ).mappings()
    return list(reversed([dict(r) for r in rows]))


def add_message(c: Connection, goal_id: UUID, role: str, msg: str, ops: int = 0) -> None:
    c.execute(
        text("INSERT INTO chat_messages (goal_id, role, text, ops_applied) VALUES (:g, CAST(:r AS chat_role), :t, :n)"),
        {"g": goal_id, "r": role, "t": msg[:800], "n": ops},
    )


def compact(goal: dict, stages: list[dict]) -> tuple[dict, dict[str, UUID]]:
    """Компактный план для промпта Помощника, как compact() в прототипе.

    UUID заменены короткими именами s1, t1…: модель меньше ошибается в id и тратит меньше токенов.
    Возвращает план и словарь «короткое имя → UUID».
    """
    alias: dict[str, UUID] = {}
    out = []
    n = 0
    for si, s in enumerate(stages, start=1):
        sid = f"s{si}"
        alias[sid] = s["id"]
        tasks = []
        for t in s["tasks"]:
            n += 1
            tid = f"t{n}"
            alias[tid] = t["id"]
            item = {"id": tid, "title": t["title"], "min": t["minutes"]}
            if t["repeat"]:
                item["repeat"] = t["repeat"]
            item |= {
                "impact": t["impact"],
                "diff": t["effective_difficulty"],
                "prio": t["priority"],
                "done": f"{t['done_count']}/{t['repeat']}" if t["repeat"] else t["is_done"],
            }
            if t["sub"]:
                sub = []
                for u in t["sub"]:
                    n += 1
                    uid = f"t{n}"
                    alias[uid] = u["id"]
                    sub.append(
                        {
                            "id": uid,
                            "title": u["title"],
                            "min": u["minutes"],
                            "diff": u["effective_difficulty"],
                            "done": u["is_done"],
                        }
                    )
                item["sub"] = sub
            tasks.append(item)
        out.append({"id": sid, "title": s["title"], "tasks": tasks})
    return {"goal": goal["title"], "stages": out}, alias


def apply_ops(c: Connection, goal_id: UUID, ops: list[Op], alias: dict[str, UUID]) -> int:
    """Применить операции Помощника. Неизвестные id пропускаются, как в прототипе. Возвращает число применённых."""
    n = 0
    for o in ops[:20]:
        tid = alias.get(getattr(o, "id", "") or "")
        is_task = tid is not None and not str(getattr(o, "id", "")).startswith("s")
        parent = c.execute(text("SELECT parent_id FROM tasks WHERE id = :t"), {"t": tid}).scalar() if is_task else None
        match o:
            case SetDifficulty() if is_task:
                c.execute(
                    text("UPDATE tasks SET my_difficulty = CAST(:v AS difficulty) WHERE id = :t"),
                    {"v": o.value, "t": tid},
                )
            case SetPriority() if is_task:
                c.execute(text("UPDATE tasks SET priority = :v WHERE id = :t"), {"v": o.value, "t": tid})
            case EditTask() if is_task:
                sets = {}
                if o.title:
                    sets["title"] = o.title
                if o.minutes:
                    sets["minutes"] = o.minutes
                if o.repeat is not None and parent is None:
                    sets["repeat_total"] = 0 if o.repeat == 1 else o.repeat
                if o.gap:
                    sets["repeat_gap"] = o.gap
                for k, v in sets.items():
                    c.execute(text(f"UPDATE tasks SET {k} = :v WHERE id = :t"), {"v": v, "t": tid})
            case AddTask():
                stage = alias.get(o.stage) if o.stage.startswith("s") else None
                if stage is None:
                    stage = c.execute(
                        text("SELECT id FROM stages WHERE goal_id = :g ORDER BY position DESC LIMIT 1"), {"g": goal_id}
                    ).scalar()
                if stage is None:
                    continue
                pos = c.execute(
                    text("SELECT coalesce(max(position), 0) + 1 FROM tasks WHERE stage_id = :s AND parent_id IS NULL"),
                    {"s": stage},
                ).scalar()
                c.execute(
                    text(
                        "INSERT INTO tasks (stage_id, position, title, minutes, impact, difficulty, priority, why, "
                        "done_criteria) VALUES (:s, :p, :title, :minutes, :impact, CAST(:difficulty AS difficulty), "
                        ":priority, :why, :done)"
                    ),
                    {"s": stage, "p": pos, **o.model_dump(exclude={"op", "stage"})},
                )
            case RemoveTask() if is_task:
                c.execute(text("DELETE FROM tasks WHERE id = :t"), {"t": tid})
            case SetHours():
                h = max(0.25, round(o.value * 4) / 4)
                c.execute(text("UPDATE goals SET hours_per_day = :h WHERE id = :g"), {"h": h, "g": goal_id})
            case SetDaysOff():
                c.execute(text("UPDATE goals SET days_off = :d WHERE id = :g"), {"d": o.value, "g": goal_id})
            case _:
                continue
        n += 1
    # этап без задач исчезает, как в прототипе
    c.execute(
        text("DELETE FROM stages s WHERE goal_id = :g AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.stage_id = s.id)"),
        {"g": goal_id},
    )
    return n
