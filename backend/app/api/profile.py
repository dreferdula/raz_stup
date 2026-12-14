"""API профиля и интервью.

Интервью: 12 вопросов. На каждый ответ сервер считает «чёткость» и спрашивает Интервьюера,
нужен ли уточняющий вопрос. Потом Профайлер собирает из ответов и рассказа о себе профиль:
сильные и слабые стороны и ещё 6 списков. На профиль опираются все остальные агенты.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine

from app.ai import agents
from app.ai.context import INTERVIEW_HINTS, INTERVIEW_QUESTIONS, PROFILE_FIELDS, InterviewAnswer, clarity, growth_level
from app.ai.deps import get_ai_service
from app.ai.llm import AIUnavailable
from app.ai.service import AIBadOutput, AILimitExceeded, AIService
from app.api.deps import CurrentUser, current_user, engine
from app.repo import profile as repo

router = APIRouter(prefix="/api", tags=["профиль"])
User = Annotated[CurrentUser, Depends(current_user)]
Eng = Annotated[Engine, Depends(engine)]
AI = Annotated[AIService, Depends(get_ai_service)]
Kind = Literal["strengths", "weaknesses", "hard", "easy", "unfinished", "style", "motivators", "blockers"]
LABELS = dict(PROFILE_FIELDS)
MIN_SOURCE = 60  # меньше — профайлеру не из чего собирать профиль, как в прототипе


class Item(BaseModel):
    id: int
    kind: Kind
    text: str
    source: Literal["interview", "manual", "detector"]


class Growth(BaseModel):
    weakness: str
    trained_tasks: int
    level: int = Field(description="1–5")


class ProfileOut(BaseModel):
    summary: str
    about: str
    items: list[Item]
    labels: dict[str, str]
    growth: list[Growth]
    interview_answered: int


class AboutIn(BaseModel):
    about: str | None = Field(None, max_length=4000)
    summary: str | None = Field(None, max_length=300, description="«Кратко о себе» можно поправить вручную")


class ItemIn(BaseModel):
    kind: Kind
    text: str = Field(min_length=1, max_length=80)
    source: Literal["manual", "detector"] = Field("manual", description="detector — человек принял окно «!»")

    @field_validator("text")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("пустой пункт")
        return v


class Question(BaseModel):
    no: int
    question: str
    hint: str
    answer: str = ""
    clarity: int | None = None
    followup_q: str | None = Field(None, description="null — ещё не проверено, '' — ответ чёткий")
    followup_a: str | None = None


class InterviewOut(BaseModel):
    questions: list[Question]
    answered: int
    total: int = len(INTERVIEW_QUESTIONS)


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=1500)


class AnswerOut(Question):
    clear: bool


class FollowupIn(BaseModel):
    answer: str = Field(min_length=1, max_length=1500)


def _profile(eng: Engine, user: CurrentUser) -> dict:
    with eng.connect() as c:
        p = repo.get_profile(c, user.id)
        grown = repo.load_profile(c, user.id)
        n = len([a for a in repo.answers(c, user.id) if a["answer"].strip()])
    growth = [
        {"weakness": k, "trained_tasks": v, "level": growth_level(v)}
        for k, v in (grown.growth if grown else {}).items()
    ]
    return {**p, "labels": LABELS, "growth": growth, "interview_answered": n}


def _interview(eng: Engine, user: CurrentUser) -> dict:
    with eng.connect() as c:
        saved = {a["question_no"]: a for a in repo.answers(c, user.id)}
    qs = []
    for i, (q, h) in enumerate(zip(INTERVIEW_QUESTIONS, INTERVIEW_HINTS, strict=True), start=1):
        a = saved.get(i, {})
        qs.append(
            {
                "no": i,
                "question": q,
                "hint": h,
                "answer": a.get("answer", ""),
                "clarity": a.get("clarity"),
                "followup_q": a.get("followup_q"),
                "followup_a": a.get("followup_a"),
            }
        )
    return {"questions": qs, "answered": sum(1 for q in qs if q["answer"].strip())}


# --- профиль ---------------------------------------------------------------------------------


@router.get("/profile", response_model=ProfileOut)
def get_profile(user: User, eng: Eng) -> dict:
    return _profile(eng, user)


@router.put("/profile/about", response_model=ProfileOut)
def set_about(body: AboutIn, user: User, eng: Eng) -> dict:
    """Рассказ о себе своими словами (можно надиктовать). Учитывается при сборке профиля."""
    with eng.begin() as c:
        if body.about is not None:
            repo.set_about(c, user.id, body.about.strip())
        if body.summary is not None:
            repo.set_summary(c, user.id, body.summary.strip())
    return _profile(eng, user)


@router.post("/profile/items", response_model=ProfileOut, status_code=status.HTTP_201_CREATED)
def add_item(body: ItemIn, user: User, eng: Eng) -> dict:
    with eng.begin() as c:
        repo.add_item(c, user.id, body.kind, body.text, body.source)
    return _profile(eng, user)


@router.delete("/profile/items/{item_id}", response_model=ProfileOut)
def delete_item(item_id: int, user: User, eng: Eng) -> dict:
    with eng.begin() as c:
        if not repo.delete_item(c, user.id, item_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пункт не найден")
    return _profile(eng, user)


@router.post("/profile/build", response_model=ProfileOut)
def build_profile(user: User, eng: Eng, ai: AI) -> dict:
    """Профайлер собирает профиль из интервью и рассказа о себе. Ручные пункты сохраняются."""
    with eng.connect() as c:
        saved = repo.answers(c, user.id)
        about = repo.get_profile(c, user.id)["about"]
    answers = [
        InterviewAnswer(a["question_no"], a["answer"], a["followup_q"] or "", a["followup_a"] or "") for a in saved
    ]
    source_len = sum(len(a.answer) + len(a.followup_a) for a in answers) + len(about)
    if source_len < MIN_SOURCE:
        raise HTTPException(
            422,
            "Пройдите интервью или расскажите о себе хотя бы в нескольких предложениях",
        )
    out = agents.profiler(ai, answers, about, agents.Caller(user.id, user.tier))
    with eng.begin() as c:
        repo.replace_from_interview(c, user.id, out.summary, {k: getattr(out, k) for k in LABELS})
    return _profile(eng, user)


@router.delete("/profile", status_code=status.HTTP_204_NO_CONTENT)
def clear_profile(user: User, eng: Eng) -> Response:
    """Удалить профиль и ответы интервью целиком."""
    with eng.begin() as c:
        repo.clear_profile(c, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- интервью --------------------------------------------------------------------------------


@router.get("/interview", response_model=InterviewOut)
def get_interview(user: User, eng: Eng) -> dict:
    return _interview(eng, user)


@router.delete("/interview", status_code=status.HTTP_204_NO_CONTENT)
def reset_interview(user: User, eng: Eng) -> Response:
    """Начать интервью заново. Профиль при этом не меняется."""
    with eng.begin() as c:
        repo.clear_answers(c, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


No = Annotated[int, Path(ge=1, le=12, description="Номер вопроса, 1–12")]


@router.put("/interview/{no}", response_model=AnswerOut)
def answer(no: No, body: AnswerIn, user: User, eng: Eng, ai: AI, check: bool = True) -> dict:
    """Сохранить ответ. Интервьюер решает, нужен ли уточняющий вопрос (check=false — без проверки).

    Если ИИ недоступен, ответ всё равно сохраняется: интервью не должно ломаться из-за сбоя.
    """
    text_ = body.answer.strip()
    followup = None
    if check:
        try:
            r = agents.interviewer(ai, INTERVIEW_QUESTIONS[no - 1], text_, agents.Caller(user.id, user.tier))
            followup = "" if r.clear else r.followup
        except (AIUnavailable, AIBadOutput, AILimitExceeded):
            # интервью не должно ломаться из-за ИИ: ответ сохраняем без уточнения
            followup = ""
    with eng.begin() as c:
        repo.save_answer(c, user.id, no, text_, clarity(text_), followup)
    q = _interview(eng, user)["questions"][no - 1]
    return {**q, "clear": not q["followup_q"]}


@router.put("/interview/{no}/followup", response_model=AnswerOut)
def answer_followup(no: No, body: FollowupIn, user: User, eng: Eng) -> dict:
    with eng.begin() as c:
        if not repo.save_followup(c, user.id, no, body.answer.strip()):
            raise HTTPException(status.HTTP_409_CONFLICT, "К этому ответу не было уточняющего вопроса")
    q = _interview(eng, user)["questions"][no - 1]
    return {**q, "clear": True}
