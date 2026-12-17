"""Разбор ответа Планировщика на лету: этапы плана отдаются по одному, как только модель их дописала.

Модель пишет JSON вида {"summary": "...", "stages": [{...}, {...}]}. Ждать конца ответа — 40 секунд
пустого экрана. Поэтому текст разбирается по мере поступления: как только в массиве "stages" закрылся
очередной объект, он проверяется схемой этапа и сразу уходит в интерфейс.

Окончательный ответ всё равно проверяется целиком (AIService.run) — здесь только предпросмотр.
"""

import json

from pydantic import ValidationError

from app.ai.schemas import PlanStage

_DECODER = json.JSONDecoder()


class PlanStream:
    def __init__(self) -> None:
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
        """Добавить кусок текста; вернуть новые события: summary и stage."""
        self.buf += chunk
        events: list[dict] = []
        if not self.summary_sent:
            s = self._summary()
            if s is not None:
                self.summary_sent = True
                events.append({"type": "summary", "text": s[:800]})
        if self.pos < 0:
            k = self.buf.find('"stages"')
            if k < 0:
                return events
            b = self.buf.find("[", k)
            if b < 0:
                return events
            self.pos = b + 1
        events += self._scan()
        return events

    def _summary(self) -> str | None:
        k = self.buf.find('"summary"')
        if k < 0:
            return None
        c = self.buf.find(":", k + 9)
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
                    stage = self._stage(buf[self.start : i + 1])
                    self.start = -1
                    if stage is not None:
                        out.append({"type": "stage", "index": self.sent, "stage": stage})
                        self.sent += 1
            elif ch == "]" and self.depth == 0:
                self.pos = len(buf) + 10**9  # массив закончился — дальше не разбираем
                return out
            i += 1
        self.pos = i
        return out

    @staticmethod
    def _stage(raw: str) -> dict | None:
        try:
            return PlanStage.model_validate(json.loads(raw)).model_dump()
        except (ValueError, ValidationError):
            return None  # битый этап не показываем; окончательный ответ всё равно проверяется целиком
