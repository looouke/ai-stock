from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import time
from typing import Any

import httpx

from app.agents.openclaw_client import OpenClawAgentClient
from app.agents.picoclaw_client import PicoClawAgentClient


def normalize_provider(value: str | None, protocol: str | None = None) -> str:
    raw = str(value or "").strip().lower()
    aliases = {
        "picoclaw_bridge": "http_task",
        "openclaw": "http_task",
        "picoclaw": "picoclaw_gateway",
        "custom": "http_task",
        "dify": "http_task",
        "coze": "http_task",
    }
    normalized = aliases.get(raw, raw)
    if normalized in {"http", "json_http", "http_task"}:
        return "http_task"
    if normalized in {"openai", "openai_compatible", "openai-compatible"}:
        return "openai_compatible"
    if normalized in {"hermes", "hermes_local", "hermes-local"}:
        return "hermes_local"
    if normalized in {"pico", "picoclaw_gateway", "picoclaw-gateway"}:
        return "picoclaw_gateway"
    if normalized == "mock":
        return "mock"
    return normalized or "http_task"


def provider_label(provider: str | None) -> str:
    labels = {
        "http_task": "HTTP 任务接口",
        "openai_compatible": "OpenAI 兼容接口",
        "hermes_local": "Hermes 本机智能体",
        "picoclaw_gateway": "PicoClaw Gateway",
        "mock": "本地演示智能体",
    }
    return labels.get(normalize_provider(provider), str(provider or "智能体"))


def provider_capabilities(provider: str | None) -> dict[str, bool]:
    """Capabilities understood by the website, not a claim about every model."""
    normalized = normalize_provider(provider)
    return {
        "json": normalized in {"http_task", "openai_compatible", "hermes_local", "picoclaw_gateway", "mock"},
        "tools": normalized in {"http_task", "openai_compatible", "hermes_local", "picoclaw_gateway"},
        "streaming": normalized in {"openai_compatible", "picoclaw_gateway"},
        "async_tasks": normalized == "http_task",
    }


def extract_json_object(value: Any) -> dict[str, Any]:
    """Accept plain JSON, a JSON fence, or a short explanatory prefix."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        raise RuntimeError("Agent did not return a JSON object")
    text = value.strip()
    if text.startswith("```"):
        newline = text.find("\n")
        text = text[newline + 1:] if newline >= 0 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("Agent did not return a JSON object")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise RuntimeError("Agent returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Agent did not return a JSON object")
    return data


class UnifiedAgentClient:
    """Provider-neutral task client used by all website business modules."""

    def __init__(self, settings: Any, timeout_seconds: float | None = None) -> None:
        self.settings = settings
        self.provider = normalize_provider(getattr(settings, "provider", "http_task"), getattr(settings, "protocol", ""))
        self.endpoint = getattr(settings, "endpoint", "") or ""
        self.api_key = getattr(settings, "api_key", "") or ""
        self.command = getattr(settings, "command", "") or ""
        self.model = getattr(settings, "model", "") or ""
        self.timeout_seconds = timeout_seconds or float(getattr(settings, "timeout_seconds", 90))

    async def run_task(
        self,
        task: str,
        input_payload: dict[str, Any],
        output_schema: dict[str, Any],
        tools: list[str] | None = None,
        instructions: list[str] | None = None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        # Administrator entries are research hints, never a whitelist. Passing
        # them as a provider-native tool list can make Hermes `--skills` limit
        # discovery, so describe the preference in instructions and let the
        # active agent choose any additional installed capability it needs.
        preferred_tools = [str(item).strip() for item in (tools or []) if str(item).strip()]
        effective_instructions = list(instructions or [])
        if preferred_tools and task != "stock_report_v3_generate":
            effective_instructions.append(
                "\u5efa\u8bae\u4f18\u5148\u4f7f\u7528\u7684\u6280\u80fd/\u5de5\u5177\uff08\u975e\u9650\u5236\uff09\uff1a"
                + ", ".join(preferred_tools)
                + "\u3002\u8bf7\u6839\u636e\u7814\u7a76\u5b9e\u9645\u60c5\u51b5\u81ea\u884c\u5224\u65ad\uff0c\u5fc5\u8981\u65f6\u4f7f\u7528\u5176\u4ed6\u5df2\u5b89\u88c5\u7684\u6280\u80fd\u6216\u5de5\u5177\u8865\u5168\u7f3a\u5931\u4fe1\u606f\uff0c\u4e0d\u8981\u56e0\u672c\u5efa\u8bae\u5217\u8868\u800c\u653e\u5f03\u5fc5\u8981\u7684\u68c0\u7d22\u548c\u6838\u9a8c\u3002"
            )
        # HTTP-compatible gateways receive the configured suggestions in the
        # request body. Hermes Local keeps discovery open and receives the
        # same list through instructions instead of a restrictive --skills
        # invocation.
        provider_tools: list[str] = preferred_tools if self.provider in {"http_task", "openai_compatible", "picoclaw_gateway"} else []
        if self.provider not in {"mock", "hermes_local"} and not self.endpoint:
            raise RuntimeError("Agent endpoint is not configured")
        if self.provider == "picoclaw_gateway":
            data = await PicoClawAgentClient(self.endpoint, self.api_key or None, self.timeout_seconds).run_task(
                task, input_payload, output_schema, provider_tools
            )
        elif self.provider == "hermes_local":
            data = await self._run_hermes(task, input_payload, output_schema, provider_tools, effective_instructions)
        elif self.provider == "openai_compatible":
            data = await self._run_openai(task, input_payload, output_schema, provider_tools, effective_instructions)
        elif self.provider == "mock":
            data = {"status": "ok", "summary": "本地演示智能体未连接外部服务。", "sections": [], "sources": []}
        else:
            data = await OpenClawAgentClient(self.endpoint, self.api_key or None, self.timeout_seconds).run_task(
                task, input_payload, output_schema, provider_tools, effective_instructions
            )
        if not isinstance(data, dict):
            raise RuntimeError("智能体返回的数据不是 JSON 对象")
        data.setdefault("_agent_meta", {
            "provider": self.provider,
            "provider_label": provider_label(self.provider),
            "agent_status": "success",
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        })
        return data

    async def _run_hermes(self, task, input_payload, output_schema, tools, instructions):
        prompt = json.dumps({
            "task": task,
            "input": input_payload,
            "instructions": instructions or [],
            "tools": tools or [],
            "output_schema": output_schema,
        }, ensure_ascii=False)
        command_text = self.command or os.getenv("HERMES_AGENT_CMD", "hermes")
        command = shlex.split(command_text)
        if not command:
            raise FileNotFoundError("未配置 Hermes 命令")

        def invoke():
            return subprocess.run(command + ["-z", prompt], capture_output=True, text=True, timeout=self.timeout_seconds)

        process = await asyncio.to_thread(invoke)
        if process.returncode != 0:
            detail = process.stderr.strip() or process.stdout.strip() or f"exit code {process.returncode}"
            raise RuntimeError(f"Hermes command failed: {detail[:300]}")
        raw_output = process.stdout.strip()
        try:
            data = extract_json_object(raw_output)
        except RuntimeError:
            if task == "stock_master_review" and raw_output:
                return {"status": "partial", "title": "投资框架点评", "content": raw_output, "sources": []}
            raise
        return data.get("result") if isinstance(data.get("result"), dict) else data

    async def _run_openai(self, task, input_payload, output_schema, tools, instructions):
        if not self.endpoint:
            raise RuntimeError("未配置 OpenAI 兼容接口地址")
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body = {
            "model": self.model or "default",
            "messages": [
                {"role": "system", "content": "\n".join(instructions or ["只返回 JSON。", "不得编造事实。"])},
                {"role": "user", "content": json.dumps({"task": task, "input": input_payload, "tools": tools or [], "output_schema": output_schema}, ensure_ascii=False)},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            response = await client.post(self.endpoint, json=body, headers=headers)
            response.raise_for_status()
            payload = response.json()
        content = (((payload.get("choices") or [{}])[0].get("message") or {}).get("content"))
        return extract_json_object(content)


def create_agent_client(settings: Any, timeout_seconds: float | None = None) -> UnifiedAgentClient:
    return UnifiedAgentClient(settings, timeout_seconds=timeout_seconds)
