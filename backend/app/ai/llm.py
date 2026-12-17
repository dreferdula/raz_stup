"""Клиенты языковой модели.

LLM — общий интерфейс. AnthropicLLM ходит в Claude API, FakeLLM отдаёт заранее
заданные ответы и нужен для тестов и разработки без ключа.
"""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from app.config import get_settings


class AIUnavailable(Exception):
    """Модель недоступна: нет ключа, сеть, лимиты, ошибка на стороне API."""


@dataclass(frozen=True)
class Message:
    role: str  # "user" | "assistant"
    content: str


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str = "end_turn"  # max_tokens — ответ обрезан по лимиту длины
    thinking_tokens: int = 0  # из них — размышления модели перед ответом (у Haiku 5.5 включены по умолчанию)


class LLM(Protocol):
    def complete(
        self, *, model: str, system: str, messages: list[Message], max_tokens: int, effort: str | None = None
    ) -> Completion: ...


class AnthropicLLM:
    def __init__(self, client=None, timeout_s: float = 90.0, effort: str | None = None):
        if client is None:
            key = get_settings().anthropic_api_key.get_secret_value()
            if not key:
                raise AIUnavailable("ANTHROPIC_API_KEY не задан")
            import anthropic

            # SDK сам повторяет запрос при 429, 5xx и обрывах сети (2 раза, с паузой)
            client = anthropic.Anthropic(api_key=key, timeout=timeout_s, max_retries=2)
        self._client = client
        self.effort = get_settings().ai_effort.strip() if effort is None else effort

    def complete(
        self, *, model: str, system: str, messages: list[Message], max_tokens: int, effort: str | None = None
    ) -> Completion:
        import anthropic

        try:
            # AI_EFFORT из .env — для опытов, перекрывает всё; иначе уровень агента; иначе — по умолчанию модели
            level = self.effort or effort
            extra = {"extra_body": {"output_config": {"effort": level}}} if level else {}
            resp = self._client.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                **extra,
            )
        except anthropic.APIError as e:
            raise AIUnavailable(type(e).__name__) from e
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        details = getattr(resp.usage, "output_tokens_details", None)
        thinking = getattr(details, "thinking_tokens", None) if details is not None else None
        if thinking is None and isinstance(details, dict):
            thinking = details.get("thinking_tokens")
        return Completion(
            text,
            resp.usage.input_tokens,
            resp.usage.output_tokens,
            getattr(resp, "stop_reason", None) or "end_turn",
            int(thinking or 0),
        )


class FakeLLM:
    """Отдаёт ответы по очереди и запоминает запросы. Исключение в очереди — выбрасывается."""

    def __init__(self, replies: Iterable[str | Exception]):
        self.replies = deque(replies)
        self.calls: list[dict] = []

    def complete(
        self, *, model: str, system: str, messages: list[Message], max_tokens: int, effort: str | None = None
    ) -> Completion:
        self.calls.append(
            {"model": model, "system": system, "messages": list(messages), "max_tokens": max_tokens, "effort": effort}
        )
        reply = self.replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, Completion):
            return reply
        return Completion(reply, input_tokens=100, output_tokens=len(reply) // 4 + 1)
