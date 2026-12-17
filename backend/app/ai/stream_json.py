"""Разбор ответа модели на лету: элементы массива отдаются по одному, как только модель их дописала.

Планировщик пишет {"summary": "...", "stages": [{...}, ...]}, Стратег — {"warning": "...", "strategies": [...]}.
Ждать конца ответа — до 40 секунд пустого экрана. Поэтому текст разбирается по мере поступления: как только
в массиве закрылся очередной объект, он проверяется схемой и сразу уходит в интерфейс.

Окончательный ответ всё равно проверяется целиком (AIService.run) — здесь только предпросмотр.
"""

import json

from pydantic import BaseModel, ValidationError

from app.ai.schemas import PlanStage, Strategy

_DECODER = json.JSONDecoder()


class ArrayStream:
    """array_key — массив, элементы которого отдаются по одному (событие item_type, поле item_type);
    head_key — строка в начале ответа (событие head_key, поле text)."""

    def __init__(self, array_key: str, model: type[BaseModel], item_type: str, head_key: str) -> None:
        self.array_key, self.model, self.item_type, self.head_key = array_key, model, item_type, head_key
        self.reset()

    def reset(self) -> None:
        """Начать заново — модель повторяет ответ после ошибки."""
        self.buf = ""
        self.pos = -1  # где продолжать разбор массива stages; -1 — массив ещё не начался
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.start = -1
        self.sent = 0
        self.summary_sent = False

    def feed(self, chunk: str) -> list[dict]:
        """Добавить кусок текста; вернуть новые события: шапку и готовые элементы."""
        self.buf += chunk
        events: list[dict] = []
        if not self.summary_sent:
            s = self._summary()
            if s is not None:
                self.summary_sent = True
                events.append({"type": self.head_key, "text": s[:800]})
        if self.pos < 0:
            k = self.buf.find(f'"{self.array_key}"')
            if k < 0:
                return events
            b = self.buf.find("[", k)
            if b < 0:
                return events
            self.pos = b + 1
        events += self._scan()
        return events

    def _summary(self) -> str | None:
        key = f'"{self.head_key}"'
        k = self.buf.find(key)
        if k < 0:
            return None
        c = self.buf.find(":", k + len(key))
        if c < 0:
            return None
        i = c + 1
        while i < len(self.buf) and self.buf[i] in " \n\r\t":
            i += 1
        try:
            val, _ = _DECODER.raw_decode(self.buf, i)
        except ValueError:
            return None  # строка ещё не дописана
        return val.strip() if isinstance(val, str) else ""

    def _scan(self) -> list[dict]:
        out = []
        buf, i = self.buf, self.pos
        while i < len(buf):
            ch = buf[i]
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str = False
            elif ch == '"':
                self.in_str = True
            elif ch == "{":
                if self.depth == 0:
                    self.start = i
                self.depth += 1
            elif ch == "}":
                self.depth -= 1
                if self.depth == 0 and self.start >= 0:
                    item = self._item(buf[self.start : i + 1])
                    self.start = -1
                    if item is not None:
                        out.append({"type": self.item_type, "index": self.sent, self.item_type: item})
                        self.sent += 1
            elif ch == "]" and self.depth == 0:
                self.pos = len(buf) + 10**9  # массив закончился — дальше не разбираем
                return out
            i += 1
        self.pos = i
        return out

    def _item(self, raw: str) -> dict | None:
        try:
            return self.model.model_validate(json.loads(raw)).model_dump()
        except (ValueError, ValidationError):
            return None  # битый элемент не показываем; окончательный ответ всё равно проверяется целиком


def PlanStream() -> ArrayStream:  # noqa: N802 — имя как у класса: так читается в коде эндпоинта
    """Этапы плана: события summary и stage."""
    return ArrayStream("stages", PlanStage, "stage", "summary")


def StrategyStream() -> ArrayStream:  # noqa: N802
    """Стратегии: события warning и strategy."""
    return ArrayStream("strategies", Strategy, "strategy", "warning")
