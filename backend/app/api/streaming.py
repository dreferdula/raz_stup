"""Ответ ИИ потоком: строки JSON (NDJSON), пока модель пишет.

Модель работает в отдельном потоке и отдаёт текст кусками в on_text; разборщик (app.ai.stream_json)
превращает его в события «готов очередной элемент». Ответ сервера читает события из очереди и сразу
отправляет их в браузер. Сохранение в базу — в work(), после полного ответа и проверки схемой.
"""

import json
import logging
import queue
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from app.ai.llm import AIUnavailable
from app.ai.service import AIBadOutput, AILimitExceeded
from app.ai.stream_json import ArrayStream

log = logging.getLogger(__name__)

OnText = Callable[[str], None]
OnRetry = Callable[[], None]


def ai_error(exc: Exception, fallback: str) -> dict:
    """Ошибка → событие потока; тексты те же, что у обработчиков ошибок в main.py."""
    if isinstance(exc, AILimitExceeded):
        reset = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        detail = (
            f"На сегодня запросы к ИИ закончились: бесплатно доступно {exc.limit} в день. "
            "Завтра лимит обновится, а план и отметки работают и без ИИ."
            if exc.tier != "pro"
            else f"Сегодня уже {exc.limit} запросов к ИИ — это наш защитный предел. Завтра он обновится."
        )
        return {"type": "error", "status": 429, "detail": detail, "reset_at": reset.isoformat()}
    if isinstance(exc, AIUnavailable):
        return {"type": "error", "status": 503, "detail": "ИИ временно недоступен, попробуйте через минуту"}
    if isinstance(exc, AIBadOutput):
        return {"type": "error", "status": 502, "detail": "ИИ ответил некорректно, попробуйте ещё раз"}
    if isinstance(exc, HTTPException):
        return {"type": "error", "status": exc.status_code, "detail": str(exc.detail)}
    return {"type": "error", "status": 500, "detail": fallback}


def stream_ai(
    parser: ArrayStream, work: Callable[[OnText, OnRetry], dict], *, name: str, fallback: str
) -> StreamingResponse:
    """work(on_text, on_retry) вызывает агента, сохраняет результат и возвращает событие "done"."""
    events: queue.Queue = queue.Queue()

    def on_text(chunk: str) -> None:
        for ev in parser.feed(chunk):
            events.put(ev)

    def on_retry() -> None:
        parser.reset()
        events.put({"type": "reset"})

    def run() -> None:
        # если человек закрыл вкладку, работа всё равно доводится до конца и сохраняется
        try:
            events.put(work(on_text, on_retry))
        except (AIUnavailable, AILimitExceeded, AIBadOutput, HTTPException) as e:
            events.put(ai_error(e, fallback))
        except Exception as e:  # noqa: BLE001 — поток не должен падать молча: браузер ждёт ответа
            log.exception("%s_failed", name)
            events.put(ai_error(e, fallback))
        finally:
            events.put(None)

    threading.Thread(target=run, name=name, daemon=True).start()

    def body():
        while (ev := events.get()) is not None:
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(
        body(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )
