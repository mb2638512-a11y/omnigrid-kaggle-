"""OpenAI-compatible LLM gateway client; works with Ollama or hosted gateways."""
from __future__ import annotations
import json
import httpx
from .config import settings

class LLMUnavailable(RuntimeError):
    pass

async def complete_json(system_prompt: str, user_prompt: str) -> dict:
    base_url = (settings.llm_base_url or "").rstrip("/")
    if not base_url or not settings.llm_model:
        raise LLMUnavailable("LLM endpoint/model is not configured")
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
            response = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
            parsed = json.loads(body["choices"][0]["message"]["content"])
            if not isinstance(parsed, dict):
                raise ValueError("LLM response must be a JSON object")
            return parsed
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMUnavailable(f"LLM request failed: {type(exc).__name__}") from exc
