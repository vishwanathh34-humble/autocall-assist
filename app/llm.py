"""Provider-neutral chat completions adapter for optional OpenAI-compatible APIs."""

from __future__ import annotations

import os
import json
from typing import Any, AsyncIterator

import httpx

from .triage import IntakeSession, SAFE_STOP_MESSAGE, make_system_prompt, update_intake


def configured() -> bool:
    return bool(os.getenv("LLM_BASE_URL") and os.getenv("LLM_MODEL"))


async def reply(session: IntakeSession, caller_text: str) -> str:
    parts: list[str] = []
    async for part in stream_reply(session, caller_text):
        parts.append(part)
    result = "".join(parts).strip()
    return result or "I did not catch that. Could you repeat the symptom?"


async def stream_reply(session: IntakeSession, caller_text: str) -> AsyncIterator[str]:
    update_intake(session, caller_text)
    if session.handoff_reason == "urgent-safety":
        yield SAFE_STOP_MESSAGE
        return
    if session.handoff_reason == "human-request":
        yield "I will try to connect you to a human service advisor now."
        return

    base_url = os.environ["LLM_BASE_URL"].rstrip("/")
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    messages: list[dict[str, str]] = [{"role": "system", "content": make_system_prompt()}]
    for item in session.transcript[-12:]:
        messages.append({"role": "user" if item["role"] == "caller" else "assistant", "content": item["text"]})

    payload: dict[str, Any] = {
        "model": os.environ["LLM_MODEL"],
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 120,
        "stream": True,
    }
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    async with httpx.AsyncClient(timeout=18.0) as client:
        async with client.stream(
            "POST",
            endpoint,
            headers=headers,
            json=payload,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data_text = line[5:].strip()
                if not data_text or data_text == "[DONE]":
                    continue
                try:
                    data = json.loads(data_text)
                    token = data.get("choices", [{}])[0].get("delta", {}).get("content")
                except (json.JSONDecodeError, IndexError, TypeError):
                    continue
                if token:
                    yield str(token)
