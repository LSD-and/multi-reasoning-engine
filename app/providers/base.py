"""模型提供方抽象。

真实模型只要能补全一段文本即可接入；角色层负责提示词与 JSON 解析。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.core.config import Settings


class ProviderError(RuntimeError):
    """模型调用失败或配置不完整。"""


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def complete(
        self,
        *,
        system: str,
        user: str,
        role: str,
        context: dict[str, Any],
    ) -> str:
        """返回模型原始文本。role/context 供 mock 等本地实现使用。"""

    async def aclose(self) -> None:
        return None


def build_provider(name: str, settings: Settings) -> LLMProvider:
    normalized = (name or "").strip().lower()
    if normalized == "mock":
        from app.providers.mock import MockProvider

        return MockProvider()
    if normalized in {"openai", "openai-compatible", "openai_compatible"}:
        from app.providers.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout=settings.llm_timeout,
            max_tokens=settings.llm_max_tokens,
        )
    raise ProviderError(f"未知的模型提供方：{name}")


def provider_catalog(settings: Settings) -> list[dict[str, Any]]:
    return [
        {
            "name": "mock",
            "label": "Mock 确定性引擎",
            "available": True,
            "description": "无需联网，固定剧本，用于演示调度与收敛逻辑",
        },
        {
            "name": "openai",
            "label": "OpenAI 兼容接口",
            "available": settings.llm_enabled,
            "description": "填写 DEBATE_LLM_BASE_URL / MODEL 后可用（OpenAI、DeepSeek、vLLM、Ollama 等）",
        },
    ]
