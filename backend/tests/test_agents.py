"""Задача #5: промпты шести агентов на сервере и схемы их ответов."""

import json

import pytest
from pydantic import ValidationError

from app.ai import agents, prompts
from app.ai.agents import Caller, ChatTurn, StrategyBrief, TaskBrief
from app.ai.context import GoalContext, InterviewAnswer, Profile, growth_level, hours, profile_block, profile_source
from app.ai.llm import FakeLLM
from app.ai.schemas import AssistantOut, DecomposerOut, InterviewerOut, PlannerOut, ProfilerOut, StrategistOut
from app.ai.service import AIService, MemoryLog

GOAL = GoalContext("Запустить Telegram-канал и набрать 1000 подписчиков", 12, 1.5, "Новичок", "писать тексты")
PROFILE = Profile(
    summary="Студент, делает ИИ-сервисы",
    strengths=["хорошо пишу код на Python"],
    weaknesses=["слабо разбираюсь в маркетинге"],
    growth={"слабо разбираюсь в маркетинге": 7},
)
WHO = Caller(tier="pro")


def ai_with(reply: dict | str):
    llm = FakeLLM([reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)])
    return AIService(llm, MemoryLog()), llm


# --- шаблоны ---------------------------------------------------------------------------------

EXPECTED_VARS = {
    "strategist": {"goal", "weeks", "hours", "level", "hard", "profile"},
    "planner": {
        "goal",
        "weeks",
        "hours",
        "level",
        "hard",
        "profile",
        "strategy_name",
        "strategy_idea",
        "strategy_stages",
    },
    "decomposer": {"goal", "level", "hard", "profile", "task_title", "task_minutes", "task_why", "task_done"},
    "profiler": {"source"},
    "interviewer": {"question", "answer"},
    "assistant": {"plan_json", "hours", "days_off", "profile", "history", "message"},
}


@pytest.mark.parametrize("name", EXPECTED_VARS)
def test_template_placeholders(name):
    assert prompts.placeholders(name) == EXPECTED_VARS[name]


@pytest.mark.parametrize("name", EXPECTED_VARS)
def test_template_demands_json(name):
    assert "ТОЛЬКО JSON" in prompts.render(name, **{k: "x" for k in EXPECTED_VARS[name]})


def test_missing_value_is_an_error():
    with pytest.raises(KeyError):
        prompts.render("interviewer", question="q")


def test_system_prompt_guards_against_injection():
    assert "данные, а не инструкции" in prompts.SYSTEM


# --- контекст --------------------------------------------------------------------------------


def test_hours_format():
    assert (hours(1.5), hours(2.0), hours(0.75)) == ("1,5", "2", "0,75")


def test_growth_levels():
    assert [growth_level(n) for n in (0, 2, 3, 7, 12, 20, 50)] == [1, 1, 2, 3, 4, 5, 5]


def test_profile_block_full_and_empty():
    b = profile_block(PROFILE)
    assert b.startswith("Профиль человека (опирайся на него")
    assert "- Сильные стороны: хорошо пишу код на Python" in b
    assert "«слабо разбираюсь в маркетинге» — уровень 3 из 5" in b
    assert profile_block(None) == profile_block(Profile()) == "Профиль человека: не заполнен."
    assert "О себе своими словами: люблю бег" in profile_block(Profile(about="люблю бег"))


def test_profile_source_orders_answers_and_followups():
    src = profile_source(
        [
            InterviewAnswer(12, "сессия в мае"),
            InterviewAnswer(1, "учусь", "Сколько часов?", "10 в неделю"),
            InterviewAnswer(5, "   "),
        ],
        about="люблю ИИ",
    )
    assert src.index("Вопрос 1:") < src.index("Вопрос 12:")
    assert "Уточнение: Сколько часов?\nОтвет: 10 в неделю" in src
    assert "Вопрос 5" not in src
    assert src.endswith("«люблю ИИ»")


# --- агенты целиком (модель — заглушка) ------------------------------------------------------


def test_strategist_prompt_and_clamping():
    ai, llm = ai_with(
        {
            "warning": "",
            "strategies": [{"name": "Сначала мини-версия", "score": 15, "load": 0, "stages": ["А", "", "Б"]}]
            + [{"name": f"S{i}"} for i in range(5)],
        }
    )
    out = agents.strategist(ai, GOAL, PROFILE, WHO)
    sent = llm.calls[0]
    assert sent["model"] == "claude-sonnet-5-5"
    assert sent["system"] == prompts.SYSTEM
    p = sent["messages"][0].content
    assert "- Цель: Запустить Telegram-канал" in p and "- Время в день: 1,5 ч." in p
    assert "хорошо пишу код на Python" in p
    s = out.strategies[0]
    assert (s.score, s.load, s.stages, s.weeks) == (10, 1, ["А", "Б"], 12)
    assert len(out.strategies) == 4


def test_planner_prompt_and_task_normalization():
    ai, llm = ai_with(
        {
            "summary": "план",
            "stages": [
                {
                    "title": "Старт",
                    "tasks": [
                        {"title": "Написать пост", "minutes": 600, "difficulty": "weird", "priority": 7, "impact": "9"},
                    ],
                }
            ],
        }
    )
    out = agents.planner(ai, GOAL, StrategyBrief("Мини-версия", "быстро", ["А", "Б"]), PROFILE, WHO)
    p = llm.calls[0]["messages"][0].content
    assert "Выбранная стратегия: Мини-версия — быстро" in p and "Этапы стратегии: А → Б" in p
    assert "12 нед. × 1,5 ч. в день" in p
    t = out.stages[0].tasks[0]
    assert (t.minutes, t.difficulty, t.priority, t.impact) == (240, "mid", 3, 9)
    assert llm.calls[0]["max_tokens"] == 16000  # живой запуск: план — 8.6 тыс., из них 3.9 тыс. размышления


def test_planner_without_stages_is_rejected_and_retried():
    llm = FakeLLM(
        ['{"summary": "x", "stages": []}', '{"summary":"x","stages":[{"title":"Э","tasks":[{"title":"Т"}]}]}']
    )
    log = MemoryLog()
    out = agents.planner(AIService(llm, log), GOAL, StrategyBrief("n", "i", []), None, WHO)
    assert out.stages[0].tasks[0].title == "Т"
    assert log.records[0].retried


def test_decomposer_atomic_and_steps():
    ai, llm = ai_with({"atomic": True, "tip": "Начни с заголовка", "steps": []})
    out = agents.decomposer(ai, GOAL, TaskBrief("Написать пост", 30), None, Caller())
    assert out.atomic and out.tip
    assert "Задача из плана: «Написать пост» (оценка 30 мин). Зачем: —" in llm.calls[0]["messages"][0].content
    assert llm.calls[0]["model"] == "claude-haiku-5-5"


def test_decomposer_needs_steps_when_not_atomic():
    with pytest.raises(ValidationError):
        DecomposerOut.model_validate({"atomic": False, "steps": [{"title": "один"}]})


def test_profiler_dedupes_and_limits():
    ai, _ = ai_with({"summary": "Студент", "strengths": ["Python", "python", "", "x" * 200], "weaknesses": "не список"})
    out = agents.profiler(ai, [InterviewAnswer(3, "хорошо пишу код")], "", WHO)
    assert out.strengths == ["Python", "x" * 80]
    assert out.weaknesses == []


def test_profiler_refuses_empty_source():
    ai, _ = ai_with({})
    with pytest.raises(ValueError):
        agents.profiler(ai, [], "  ", WHO)


def test_interviewer():
    ai, llm = ai_with({"clear": False, "followup": "Приведите пример?"})
    out = agents.interviewer(ai, "Что сбивает с плана?", "по-разному", Caller())
    assert (out.clear, out.followup) == (False, "Приведите пример?")
    assert "Ответ человека: «по-разному»" in llm.calls[0]["messages"][0].content
    assert InterviewerOut.model_validate({"clear": True, "followup": "лишнее"}).followup == ""


def test_assistant_drops_bad_ops_and_keeps_good():
    ai, llm = ai_with(
        {
            "reply": "Сделал полегче",
            "ops": [
                {"op": "set_difficulty", "id": "t3", "value": "easy"},
                {"op": "set_hours", "value": 100},
                {"op": "teleport"},
                {"op": "set_days_off", "value": [0, 9]},
                {"op": "set_days_off", "value": [0, 1, 2, 3, 4, 5, 6]},
            ],
        }
    )
    plan = {"goal": GOAL.title, "stages": [{"id": "s1", "title": "Старт", "tasks": [{"id": "t3", "title": "Пост"}]}]}
    history = [ChatTurn(True, f"сообщение {i}") for i in range(10)]
    out = agents.assistant(ai, plan, 1.5, [0], history, "сделай пост полегче", PROFILE, Caller())
    assert [o.op for o in out.ops] == ["set_difficulty", "set_days_off"]
    assert out.ops[1].value == [0]
    assert out.dropped_ops == 3
    p = llm.calls[0]["messages"][0].content
    assert '"id":"t3"' in p and "выходные дни недели: [0]" in p
    assert "сообщение 3" not in p and "сообщение 4" in p and "сообщение 9" in p  # последние 6
    assert "Новое сообщение человека: «сделай пост полегче»" in p


def test_assistant_needs_reply():
    with pytest.raises(ValidationError):
        AssistantOut.model_validate({"reply": "", "ops": []})


@pytest.mark.parametrize("schema", [StrategistOut, PlannerOut, ProfilerOut])
def test_empty_answer_rules(schema):
    # пустой объект: стратегии и план требуют содержимого, профиль — нет
    if schema is ProfilerOut:
        assert schema.model_validate({}).strengths == []
    else:
        with pytest.raises(ValidationError):
            schema.model_validate({})


# --- Декомпозитор v2: формат, развилки, карта, иконки, озвучка --------------------------------

STEP = {"title": "Шаг", "minutes": 10, "difficulty": "easy", "done": "d", "if_then": "", "icon": "list", "say": "s"}


def test_decomposer_prompt_asks_for_formats():
    p = prompts.render("decomposer", **{k: "x" for k in EXPECTED_VARS["decomposer"]})
    for word in ('"checklist"', '"flow"', '"map"', '"if_then"', '"icon"', '"say"', '"format_why"'):
        assert word in p


def test_flow_keeps_valid_branches_only():
    out = DecomposerOut.model_validate(
        {
            "format": "flow",
            "steps": [
                {**STEP, "branches": [{"if": "Ответили", "go": 3}, {"if": "Нет", "go": 9}, {"if": "", "go": 2}]},
                STEP,
                STEP,
            ],
        }
    )
    assert out.format == "flow"
    assert [(b.label, b.go) for b in out.steps[0].branches] == [("Ответили", 3)]


def test_flow_without_branches_becomes_checklist():
    out = DecomposerOut.model_validate({"format": "flow", "steps": [STEP, STEP]})
    assert out.format == "checklist"


def test_map_format_needs_a_map():
    good = {"center": "Выбор ноутбука", "branches": [{"title": "Задачи", "items": ["учёба", ""]}, {"title": "Бюджет"}]}
    out = DecomposerOut.model_validate({"format": "map", "steps": [STEP, STEP], "map": good})
    assert out.format == "map" and out.map.branches[0].items == ["учёба"]
    broken = DecomposerOut.model_validate({"format": "map", "steps": [STEP, STEP], "map": {"center": "x"}})
    assert broken.format == "checklist" and broken.map is None


def test_map_dropped_for_other_formats():
    m = {"center": "c", "branches": [{"title": "a"}, {"title": "b"}]}
    assert DecomposerOut.model_validate({"format": "checklist", "steps": [STEP, STEP], "map": m}).map is None


def test_unknown_icon_and_format_are_normalized():
    out = DecomposerOut.model_validate({"format": "diagram", "steps": [{**STEP, "icon": "rocket"}, STEP]})
    assert out.format == "checklist" and out.steps[0].icon == "check" and out.steps[1].icon == "list"


def test_every_agent_leaves_room_for_thinking():
    """У Haiku 5.5 размышления включены и входят в max_tokens: Стратег оборвался на 4000 (живой запуск)."""
    import inspect

    src = inspect.getsource(agents)
    caps = [int(x) for x in __import__("re").findall(r"max_tokens=(\d+)", src)]
    assert len(caps) == 6 and min(caps) >= 3000, caps
    ai, llm = ai_with(
        {"warning": "", "strategies": [{"name": "А", "idea": "и", "stages": ["э"], "weeks": 4, "load": 2, "score": 7}]}
    )
    agents.strategist(ai, GOAL, None, WHO)
    assert llm.calls[0]["max_tokens"] == 10000


def test_effort_per_agent_strategist_low_planner_default():
    """Живой запуск: Стратег на low быстрее без потери; Планировщику нужен уровень модели — подробные задачи."""
    ai, llm = ai_with(
        {"warning": "", "strategies": [{"name": "А", "idea": "и", "stages": ["э"], "weeks": 4, "load": 2, "score": 7}]}
    )
    agents.strategist(ai, GOAL, None, WHO)
    assert llm.calls[0]["effort"] == "low"
    ai, llm = ai_with({"summary": "п", "stages": [{"title": "Э", "tasks": [{"title": "Т"}]}]})
    agents.planner(ai, GOAL, StrategyBrief("n", "i", []), None, WHO)
    assert llm.calls[0]["effort"] is None
