"""Зависимость FastAPI: сервис ИИ с настоящим клиентом Claude и журналом в базе.

В тестах подменяется через app.dependency_overrides[get_ai_service].
"""

from app.ai.llm import AnthropicLLM
from app.ai.service import AIService, DbLog
from app.db import get_engine


def get_ai_service() -> AIService:
    return AIService(AnthropicLLM(), DbLog(get_engine()))
