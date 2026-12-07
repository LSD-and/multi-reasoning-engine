"""OpenAI 兼容接口：/chat/completions。

适配 OpenAI、DeepSeek、通义、vLLM、Ollama 等提供兼容协议的服务。
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.providers.base import LLMProvider, ProviderError


class OpenAICompatibleProvider(LLMProvider):
    name = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        max_tokens: int = 16384,
    ) -> None:
        if not base_url.strip() or not model.strip():
            raise ProviderError(
                "OpenAI 兼容提供方缺少配置：请设置 DEBATE_LLM_BASE_URL 与 DEBATE_LLM_MODEL"
            )
        self._endpoint = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key.strip()
        self._model = model
        self._max_tokens = max_tokens
        self._client = httpx.AsyncClient(timeout=timeout)

    async def complete(
        self,
        *,
        system: str,
        user: str,
        role: str,
        context: dict[str, Any],
    ) -> str:
        content: Any = user
        if context.get("images"):
            content = [{"type": "text", "text": user}]
            for image in context["images"]:
                content.append({"type": "text", "text": image["name"]})
                content.append({"type": "image_url", "image_url": {"url": image["data_url"]}})
        payload = {
            "model": self._model,
            "temperature": 0.2,
            "max_tokens": self._max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await self._client.post(
                    self._endpoint, json=payload, headers=headers
                )
                if response.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.8)
                    continue
                response.raise_for_status()
                data = response.json()
                return str(data["choices"][0]["message"]["content"])
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    await asyncio.sleep(0.8)

        raise ProviderError(f"模型调用失败：{last_error}") from last_error

    async def aclose(self) -> None:
        await self._client.aclose()
