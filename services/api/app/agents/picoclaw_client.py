from __future__ import annotations

from typing import Any
import json

import websockets


class PicoClawAgentClient:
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
    ) -> dict[str, Any]:
        if not self.endpoint:
            raise RuntimeError("PicoClaw endpoint is not configured")
        if not self.endpoint.startswith(("ws://", "wss://")):
            raise RuntimeError("PicoClaw endpoint must be a WebSocket URL, for example ws://host:18790/pico")

        payload = {
            "type": "task",
            "task": task,
            "input": input_payload,
            "tools": tools or [],
            "output_schema": output_schema,
            "instructions": [
                "Return strict JSON only.",
                "Use public information and provided evidence only.",
                "Do not provide guaranteed returns or deterministic trading instructions.",
                "Include uncertainty, risks, and source-aware reasoning.",
            ],
        }
        headers = {}
        subprotocols = None
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
            subprotocols = [f"token.{self.api_key}"]

        async with websockets.connect(
            self.endpoint,
            additional_headers=headers or None,
            subprotocols=subprotocols,
            open_timeout=min(self.timeout_seconds, 15),
            ping_timeout=min(self.timeout_seconds, 15),
        ) as websocket:
            await websocket.send(json.dumps(payload, ensure_ascii=False))
            raw = await websocket.recv()

        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"PicoClaw returned non-JSON response: {raw[:120]}") from exc
        return self._unwrap_response(data)

    def _unwrap_response(self, data: dict[str, Any]) -> dict[str, Any]:
        for key in ("data", "result", "output", "response", "message"):
            value = data.get(key)
            if isinstance(value, dict):
                return value
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    return parsed
        return data
