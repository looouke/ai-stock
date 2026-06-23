from __future__ import annotations

from typing import Any

import httpx


class OpenClawAgentClient:
    def __init__(
        self,
        endpoint: str | None,
        api_key: str | None = None,
        timeout_seconds: float = 90,
    ) -> None:
        self.endpoint = endpoint
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    async def run_task(
        self,
        task: str,
        input_payload: dict[str, Any],
        output_schema: dict[str, Any],
        tools: list[str] | None = None,
        instructions: list[str] | None = None,
    ) -> dict[str, Any]:
        if not self.endpoint:
            raise RuntimeError("OPENCLAW_ENDPOINT is not configured")

        default_instructions = [
            "Return strict JSON only.",
            "Use public information and provided evidence only.",
            "Do not provide guaranteed returns or deterministic trading instructions.",
            "Include uncertainty, risks, and source-aware reasoning.",
        ]
        payload = {
            "task": task,
            "input": input_payload,
            "tools": tools or [],
            "output_schema": output_schema,
            "instructions": instructions or default_instructions,
        }
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            response = await client.post(self.endpoint, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

        return self._unwrap_response(data)

    def _unwrap_response(self, data: dict[str, Any]) -> dict[str, Any]:
        for key in ("data", "result", "output", "response"):
            value = data.get(key)
            if isinstance(value, dict):
                return value
        return data
