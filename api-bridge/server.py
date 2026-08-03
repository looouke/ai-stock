#!/usr/bin/env python3
"""
API Bridge Server — zero-dependency JSON task router for picoclaw.
Uses baidu-search + tencent-news + web tools for real results.
Extensible: add handlers to TASK_REGISTRY.
"""
import json
import os
import subprocess
import sys
import threading
import time
import importlib
import traceback
import re
import html
import urllib.parse
import shlex
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone, timedelta

PORT = int(os.environ.get("API_BRIDGE_PORT", "8765"))
TZ = timezone(timedelta(hours=8))


def configured_timeout(name, default, minimum=30, maximum=600):
    """Read a bounded task timeout without letting a malformed env value break a task."""
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))

# ── Helpers ────────────────────────────────────────────────

def now_str():
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")

def month_cn():
    d = datetime.now(TZ)
    return f"{d.year}年{d.month}月"

def today_cn():
    d = datetime.now(TZ)
    return f"{d.year}年{d.month}月{d.day}日"

def input_value(req, key, default=""):
    value = req.get("input", {}).get(key, default)
    return value if value not in (None, "") else default

def safe_text(value, limit=240):
    text = str(value or "")
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]

def category_from_query(query):
    text = query.lower()
    if any(word in query for word in ["央行", "LPR", "货币政策", "利率", "MLF"]):
        return "policy"
    if any(word in query for word in ["CPI", "PPI", "PMI", "社融", "M2", "经济数据"]):
        return "macro"
    if any(word in query for word in ["财报", "业绩", "分红", "公告", "上市公司"]):
        return "company"
    if any(word in query for word in ["IPO", "新股", "申购", "可转债"]):
        return "ipo"
    if any(word in query for word in ["美联储", "美国", "国际", "海外"]):
        return "global"
    if any(word in text for word in ["sentiment", "股吧", "雪球", "舆情"]):
        return "sentiment"
    return "market"

def extract_search_items(raw_text, query, source, max_items=5):
    """Normalize loose search output into website-friendly evidence items."""
    text = str(raw_text or "")
    items = []

    parsed_items = parse_search_result_objects(raw_text)
    for data in parsed_items[:max_items]:
        title = data.get("title") or data.get("name") or data.get("headline") or ""
        url = data.get("url") or data.get("link") or data.get("source_url") or ""
        summary = data.get("content") or data.get("snippet") or data.get("summary") or data.get("description") or ""
        published_at = data.get("date") or data.get("published_at") or data.get("published_date") or ""
        if title or summary or url:
            items.append(make_source_item(
                title=title or summary or query,
                summary=summary or title or url,
                url=url,
                source_name=data.get("website") or data.get("source_name") or source,
                published_at=published_at,
                query=query,
            ))

    if items:
        return items[:max_items]

    # Try to recover common JSON-looking search result fields from raw text.
    object_chunks = re.findall(r"\{[^{}]*(?:\"title\"|\"url\"|\"content\")[^{}]*\}", text, flags=re.S)
    for chunk in object_chunks[:max_items]:
        try:
            data = json.loads(chunk)
        except Exception:
            data = {}
        title = data.get("title") or data.get("name") or ""
        url = data.get("url") or data.get("link") or ""
        summary = data.get("content") or data.get("snippet") or data.get("summary") or ""
        published_at = data.get("date") or data.get("published_at") or ""
        if title or summary:
            items.append(make_source_item(
                title=title or query,
                summary=summary or title,
                url=url,
                source_name=data.get("website") or source,
                published_at=published_at,
                query=query,
            ))

    if items:
        return items[:max_items]

    lines = [safe_text(line, 300) for line in text.splitlines() if safe_text(line, 300)]
    for index, line in enumerate(lines[:max_items], start=1):
        title, summary = split_title_summary(line, query)
        items.append(make_source_item(
            title=title or f"{query} 线索 {index}",
            summary=summary or title or line,
            url=extract_url(line),
            source_name=source,
            published_at="",
            query=query,
        ))

    if not items and text:
        title, summary = split_title_summary(safe_text(text, 500), query)
        items.append(make_source_item(
            title=title or query,
            summary=summary or safe_text(text, 240),
            url=extract_url(text),
            source_name=source,
            published_at="",
            query=query,
        ))
    return items[:max_items]

def parse_search_result_objects(value):
    """Recursively extract search result dicts from JSON-like tool output."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            return parse_search_result_objects(json.loads(text))
        except Exception:
            results = []
            for match in re.findall(r"(\[[\s\S]*?\]|\{[\s\S]*?\})", text):
                try:
                    results.extend(parse_search_result_objects(json.loads(match)))
                except Exception:
                    continue
            return results
    if isinstance(value, list):
        results = []
        for item in value:
            results.extend(parse_search_result_objects(item))
        return results
    if isinstance(value, dict):
        keys = set(value.keys())
        if keys & {"url", "link", "source_url"} and keys & {"title", "name", "content", "snippet", "summary"}:
            return [value]
        results = []
        for key in ("results", "items", "data", "references", "messages", "content", "output", "result"):
            if key in value:
                results.extend(parse_search_result_objects(value.get(key)))
        return results
    return []

def split_title_summary(line, fallback_title):
    parts = re.split(r"[:：]\s*", line, maxsplit=1)
    if len(parts) == 2 and len(parts[0]) >= 4:
        return safe_text(parts[0], 80), safe_text(parts[1], 240)
    return safe_text(fallback_title, 80), safe_text(line, 240)

def extract_url(text):
    match = re.search(r"https?://[^\s\"'<>，。)）]+", str(text or ""))
    return match.group(0) if match else ""

def make_source_item(title, summary, url="", source_name="", published_at="", query=""):
    return {
        "title": safe_text(title, 90),
        "summary": safe_text(summary, 260),
        "source_name": safe_text(source_name or "公开信息", 40),
        "source_url": url or "",
        "published_at": safe_text(published_at, 32),
        "category": category_from_query(query),
        "importance": 4 if any(word in query for word in ["央行", "政策", "财报", "IPO", "大盘", "个股"]) else 3,
        "tags": [tag for tag in [category_from_query(query), "搜索", source_name] if tag],
        "query": query,
    }

def collect_items_for_queries(queries, max_per_query=3, timeout=30):
    results = {}
    lock = threading.Lock()

    def worker(q):
        text, source = search_all(q)
        if text:
            items = extract_search_items(text, q, source, max_items=max_per_query)
            with lock:
                results[q] = {"source": source, "items": items}

    threads = [threading.Thread(target=worker, args=(q,)) for q in queries]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=timeout)

    items = []
    sections = []
    for q in queries:
        result = results.get(q)
        if not result:
            continue
        q_items = result["items"]
        items.extend(q_items)
        sections.append({
            "query": q,
            "source": result["source"],
            "count": len(q_items),
            "items": q_items,
        })
    return items, sections

def standard_response(title, summary, sections=None, sources=None, bullets=None, warnings=None, extra=None):
    payload = {
        "status": "ok",
        "title": safe_text(title, 120),
        "summary": safe_text(summary, 360),
        "bullets": bullets or [],
        "sections": sections or [],
        "sources": sources or [],
        "risk_factors": [
            "公开信息可能存在延迟、缺漏或转载误差，应结合公告、行情和财务数据交叉验证。",
            "本内容仅供参考，不构成投资建议。",
        ],
        "warnings": warnings or [],
        "compliance_note": "仅供参考，不构成投资建议。",
        "generated_at": now_str(),
    }
    if extra:
        payload.update(extra)
    return payload

def run_cmd(cmd, timeout=30):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip(), r.stderr.strip(), r.returncode
    except subprocess.TimeoutExpired:
        return "", "timeout", -1

def search_baidu(query, count=5):
    """Use baidu-search skill for results."""
    script = "/root/.picoclaw/workspace/skills/baidu-search/scripts/search.py"
    payload = json.dumps({"query": query, "count": count, "freshness": "pm"}, ensure_ascii=False)
    cmd = f"python3 {shlex.quote(script)} {shlex.quote(payload)} 2>/dev/null"
    out, _, _ = run_cmd(cmd, timeout=20)
    if not out:
        return ""
    try:
        data = json.loads(out)
        items = parse_search_result_objects(data)
        if items:
            return json.dumps(items[:count], ensure_ascii=False)
        return out[:4000]
    except:
        return out[:4000]

def search_tencent(query, limit=5):
    """Use tencent-news via simple HTTP fetch."""
    # Use a simpler approach — direct curl to tencent news search
    import urllib.parse
    encoded = urllib.parse.quote(query)
    out, _, _ = run_cmd(
        f'curl -s "https://www.qq.com/search?query={encoded}" 2>/dev/null | head -c 5000',
        timeout=15
    )
    if out and len(out) > 100:
        return f"(tencent-news raw HTML, {len(out)} bytes)"
    return ""

def search_duckduckgo(query):
    """Fallback DuckDuckGo search."""
    encoded = urllib.parse.quote(query)
    out, _, _ = run_cmd(
        f'curl -s "https://html.duckduckgo.com/html/?q={encoded}" 2>/dev/null | '
        f'grep -oP "class=\\"result__snippet\\">\\K[^<]+" 2>/dev/null | head -3',
        timeout=15
    )
    return out[:1500] if out else ""

def search_all(query):
    """Try multiple search engines, return first with results."""
    # Try baidu first (best for CN content)
    result = search_baidu(query)
    if result:
        return result, "baidu-search"
    # Try DuckDuckGo
    result = search_duckduckgo(query)
    if result:
        return result, "duckduckgo"
    return "", "none"

def extract_json_object(text):
    """Parse JSON from strict JSON or markdown/code-fenced model output."""
    if isinstance(text, dict):
        return text
    raw = str(text or "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        pass
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.S | re.I)
    if fence:
        try:
            return json.loads(fence.group(1))
        except Exception:
            pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except Exception:
            pass
    # A market-closed answer is still useful even when an agent wraps it in
    # prose or fails to escape quotation marks within closed_reason. Recover
    # only this conservative state instead of treating it as an agent outage.
    if re.search(r'"market_open"\s*:\s*false', raw, flags=re.I):
        fields = {}
        for key in ("report_date", "session", "closed_reason"):
            match = re.search(
                rf'"{key}"\s*:\s*"(.*?)(?="\s*,\s*"[a-z_]+"\s*:|"\s*\}}|$)',
                raw,
                flags=re.S | re.I,
            )
            if match:
                fields[key] = safe_text(match.group(1).replace("`", ""), 280)
        return {"market_open": False, **fields}
    return {}


def is_direct_source_url(value):
    """Reject search/result pages while accepting direct public evidence URLs."""
    try:
        parsed = urllib.parse.urlparse(str(value or "").strip())
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    host = parsed.netloc.lower()
    path = parsed.path.lower()
    blocked = ("google.", "bing.", "baidu.com/s", "so.com/s", "sogou.com/web", "tavily.com/search")
    return not any(token in f"{host}{path}" for token in blocked)


def normalize_report_sources(data):
    """Preserve common source aliases from model output without inventing evidence."""
    raw_sources = data.get("sources") or data.get("references") or data.get("citations") or []
    if not isinstance(raw_sources, list):
        return []
    sources, seen = [], set()
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("source_url") or item.get("link") or "").strip()
        if not is_direct_source_url(url) or url in seen:
            continue
        seen.add(url)
        sources.append({
            "title": safe_text(item.get("title") or item.get("name") or "公开信息", 180),
            "source_name": safe_text(item.get("source_name") or item.get("source") or item.get("publisher") or "公开来源", 80),
            "url": url,
            "published_at": safe_text(item.get("published_at") or item.get("date") or item.get("time") or "", 48),
        })
    return sources

def request_instructions(req):
    instructions = []
    for value in req.get("instructions") or []:
        if str(value or "").strip():
            instructions.append(str(value).strip())
    for value in req.get("input", {}).get("requirements") or []:
        if str(value or "").strip() and str(value).strip() not in instructions:
            instructions.append(str(value).strip())
    return instructions

def compact_raw_news_for_prompt(raw_news, limit=18):
    compact = []
    for index, item in enumerate(raw_news[:limit], start=1):
        if not isinstance(item, dict):
            continue
        compact.append({
            "id": item.get("id") or f"raw-{index}",
            "date": item.get("date") or "",
            "time": item.get("time") or "",
            "title": safe_text(item.get("title"), 140),
            "summary": safe_text(item.get("summary"), 520),
            "source_name": safe_text(item.get("source_name") or item.get("source"), 60),
            "source_url": item.get("source_url") or item.get("url") or "",
            "tags": item.get("tags") or [],
        })
    return compact

def build_calendar_event_prompt(req, event_date, raw_news):
    instructions = request_instructions(req)
    compact_news = compact_raw_news_for_prompt(raw_news)
    default_prompt = [
        "你是财经日历编辑，请从原始新闻池中提炼真正适合放入财经日历的事件节点。",
        "不要复述新闻标题，不要输出泛泛新闻。优先识别有明确日期或时间窗口的宏观数据、央行/LPR/MLF/美联储、监管/交易所政策、地缘政治转折、财报披露、IPO申购上市、分红除权、重大公司公告。",
        "每个事件必须说明为什么重要，以及可能影响的市场变量。禁止给出确定性投资建议。",
    ]
    output_contract = {
        "events": [
            {
                "date": "YYYY-MM-DD",
                "time": "HH:MM 或 全天 或 待公布",
                "category": "macro|policy|geopolitics|company|ipo|market|global",
                "title": "不要超过36个汉字的事件节点标题",
                "summary": "80-180字，说明事件的重要性、影响变量和核验依据",
                "impact": "positive|neutral|negative|uncertain",
                "importance": 1,
                "source_name": "主要来源名称",
                "source_url": "主要来源链接",
                "tags": ["标签"]
            }
        ]
    }
    payload = {
        "task": "calendar_event_extract",
        "date": event_date,
        "instructions": instructions or default_prompt,
        "output_contract": output_contract,
        "raw_news": compact_news,
    }
    return (
        "请严格输出 JSON，不要输出 Markdown，不要解释。\n"
        "JSON 顶层必须是对象，并包含 events 数组。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )

def hermes_skill_names(tools):
    """Map website aliases to installed Hermes skill identifiers when configured.

    Passing an unknown alias to ``hermes --skills`` can make a one-shot task
    load unsuccessfully or spend its whole budget resolving skills. Treat the
    website values as aliases unless explicit pass-through is enabled.
    """
    requested = [str(tool).strip() for tool in (tools or []) if str(tool).strip()]
    # Website task settings historically used generic aliases. Resolve the
    # supported aliases locally and ignore unknown values by default, so an
    # old admin setting cannot make a Hermes invocation fail before analysis.
    builtin_mapping = {
        "market-data": ["a-stock-data", "akshare-stock"],
        "announcement-search": ["baidu-finance-search", "baidu-search"],
        "news-search": ["baidu-finance-search", "tavily-search", "news-summary"],
        "sentiment-search": ["news-summary"],
        "aistockresearcher": ["a-stock-analysis"],
    }
    known_skill_ids = {
        "a-stock-analysis", "a-stock-data", "akshare-stock", "baidu-finance-search",
        "baidu-search", "tavily-search", "news-summary", "tencent-news", "xueqiu",
        "tushare-pro", "ths-advanced-analysis", "hithink-market-query",
    }
    raw_mapping = os.environ.get("HERMES_SKILL_MAP", "").strip()
    if not raw_mapping:
        passthrough = os.environ.get("HERMES_PASS_THROUGH_SKILLS", "").strip().lower()
        resolved = []
        for tool in requested:
            if tool in builtin_mapping:
                resolved.extend(builtin_mapping[tool])
            elif tool in known_skill_ids or passthrough in {"1", "true", "yes"}:
                resolved.append(tool)
        return list(dict.fromkeys(resolved))
    try:
        mapping = json.loads(raw_mapping)
    except json.JSONDecodeError:
        return []
    resolved = []
    for tool in requested:
        value = mapping.get(tool, tool) if isinstance(mapping, dict) else tool
        values = value if isinstance(value, list) else [value]
        resolved.extend(str(item).strip() for item in values if str(item).strip())
    return list(dict.fromkeys(resolved))


def run_picoclaw_agent_json(prompt, timeout=90, tools=None):
    """Call Hermes or a compatible PicoClaw/LLM command and extract strict JSON.

    Hermes mode is preferred when HERMES_AGENT_CMD is configured. It runs:
    ``hermes --oneshot <prompt> [--skills ...]`` and expects the final response
    to be a JSON object. Remaining variables retain PicoClaw compatibility.

    Configure one of these env vars in the PicoClaw container:
    - PICOCLAW_AGENT_CMD
    - PICOCLAW_LLM_CMD
    - API_BRIDGE_LLM_CMD

    The command receives the full prompt on stdin and should print JSON.
    """
    if len(prompt) > 16000:
        prompt = prompt[:16000] + "\n\n[内容过长，已截断，请基于以上证据输出JSON。]"
    hermes_cmd = os.environ.get("HERMES_AGENT_CMD", "").strip()
    if hermes_cmd:
        try:
            command = shlex.split(hermes_cmd) + ["--oneshot", prompt]
            skills = hermes_skill_names(tools)
            if skills:
                command.extend(["--skills", ",".join(skills)])
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {}, "hermes_timeout"
        except Exception as exc:
            return {}, f"hermes_error:{exc}"
        data = extract_json_object(proc.stdout)
        if data:
            return data, "hermes_ok" if proc.returncode == 0 else f"hermes_ok_nonzero:{proc.returncode}"
        detail = safe_text(proc.stderr or proc.stdout, 300)
        return {}, f"hermes_invalid_json:{detail}" if proc.returncode == 0 else f"hermes_nonzero:{proc.returncode}:{detail}"

    cmd = (
        os.environ.get("PICOCLAW_AGENT_CMD")
        or os.environ.get("PICOCLAW_LLM_CMD")
        or os.environ.get("API_BRIDGE_LLM_CMD")
        or ""
    ).strip()
    if not cmd:
        return {}, "no_agent_command"
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {}, "agent_timeout"
    except Exception as exc:
        return {}, f"agent_error:{exc}"
    data = extract_json_object(proc.stdout)
    if data:
        if proc.returncode == 0:
            return data, "agent_ok"
        return data, f"agent_ok_nonzero:{proc.returncode}"
    if proc.returncode != 0:
        detail = safe_text(proc.stderr or proc.stdout, 300)
        return {}, f"agent_nonzero:{proc.returncode}:{detail}"
    return {}, "agent_invalid_json"

def normalize_ai_calendar_events(data, event_date):
    raw_events = data.get("events") or data.get("items") or []
    if not isinstance(raw_events, list):
        return []
    events = []
    seen = set()
    for index, item in enumerate(raw_events, start=1):
        if not isinstance(item, dict):
            continue
        title = safe_text(item.get("title"), 80)
        summary = safe_text(item.get("summary"), 300)
        if not title or not summary:
            continue
        key = re.sub(r"\W+", "", f"{item.get('date') or event_date}{title}".lower())[:96]
        if key in seen:
            continue
        seen.add(key)
        source_url = item.get("source_url") or item.get("url") or ""
        source_name = safe_text(item.get("source_name") or item.get("source") or "AI事件提炼", 60)
        events.append({
            "date": item.get("date") or event_date,
            "time": normalize_event_time(item.get("time") or "", index),
            "category": item.get("category") or category_from_query(f"{title} {summary}"),
            "title": title,
            "summary": summary,
            "impact": item.get("impact") or "uncertain",
            "importance": safe_importance_value(item.get("importance"), 5 if index == 1 else 4),
            "source_name": source_name,
            "source_url": source_url,
            "tags": list(dict.fromkeys([str(tag) for tag in (item.get("tags") or []) if str(tag).strip()] + ["AI提炼"]))[:6],
        })
    return events[:12]

def build_calendar_collect_prompt(req, date_text, month, queries, max_items):
    instructions = request_instructions(req)
    default_prompt = [
        "你是财经日历信息采集员。请围绕指定日期或月份采集中国A股相关的财经日历新闻线索。",
        "优先使用可核验的第三方新闻页、交易所公告、监管机构公告、上市公司公告、宏观数据发布日程、央行政策窗口、IPO/可转债/分红除权等信息。",
        "不要返回搜索引擎结果页，不要返回无来源链接的内容，不要返回解析日志、错误信息或网页导航碎片。",
        "每条结果必须是可进入后续AI事件提炼的原始新闻/公告线索。",
    ]
    output_contract = {
        "items": [
            {
                "title": "新闻或公告标题",
                "summary": "80-180字，说明主要事实和日历价值",
                "source_name": "来源名称",
                "source_url": "https://...",
                "published_at": "YYYY-MM-DD HH:mm 或空",
                "time": "HH:MM 或空",
                "category": "macro|policy|company|ipo|global|market|news",
                "importance": 1,
                "tags": ["标签"],
                "query": "使用的检索关键词"
            }
        ]
    }
    payload = {
        "task": "calendar_news_collect",
        "date": date_text,
        "month": month,
        "max_items": max_items,
        "queries": queries,
        "instructions": instructions or default_prompt,
        "output_contract": output_contract,
    }
    return (
        "请严格输出 JSON，不要输出 Markdown，不要解释。\n"
        "JSON 顶层必须是对象，并包含 items 数组。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )

def normalize_ai_calendar_items(data, date_text, max_items):
    raw_items = data.get("items") or data.get("sources") or data.get("events") or []
    if not isinstance(raw_items, list):
        return []
    items = []
    seen = set()
    for index, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            continue
        title = safe_text(item.get("title") or item.get("name"), 100)
        summary = safe_text(item.get("summary") or item.get("content") or item.get("snippet"), 320)
        source_url = item.get("source_url") or item.get("url") or item.get("link") or ""
        if not is_valid_collect_item(title, summary, source_url):
            continue
        key = re.sub(r"\W+", "", f"{source_url or title}".lower())[:100]
        if key in seen:
            continue
        seen.add(key)
        query = item.get("query") or ""
        category = item.get("category") or category_from_query(f"{title} {summary} {query}")
        items.append({
            "title": title,
            "summary": summary,
            "source_name": safe_text(item.get("source_name") or item.get("source") or item.get("website") or "公开信息", 60),
            "source_url": source_url,
            "published_at": safe_text(item.get("published_at") or item.get("published_date") or item.get("date") or "", 32),
            "time": safe_text(item.get("time") or "", 16),
            "category": category,
            "importance": max(1, min(5, int(item.get("importance") or (5 if index == 1 else 4)))),
            "tags": list(dict.fromkeys([str(tag) for tag in (item.get("tags") or []) if str(tag).strip()] + ["AI采集"]))[:6],
            "query": query,
        })
    return items[:max_items]

def is_valid_collect_item(title, summary, source_url):
    title_text = safe_text(title, 120).strip().strip('"').strip("'")
    summary_text = safe_text(summary, 260).strip()
    bad_titles = {
        "success parse request body",
        "id",
        "url",
        "query",
        "count",
        "freshness",
        "[",
        "{",
        "}",
        "]",
        "error",
    }
    if not title_text or title_text.lower() in bad_titles:
        return False
    if title_text.startswith('"') or title_text.endswith('",') or title_text.endswith("',"):
        return False
    if summary_text.lower().startswith(("http error", "httpsconnectionpool", "429 client error", "max retries exceeded")):
        return False
    if not source_url or not str(source_url).startswith(("http://", "https://")):
        return False
    return True

def safe_importance_value(value, fallback=3):
    try:
        number = int(value)
    except Exception:
        text = str(value or "")
        if any(word in text for word in ["高", "重要", "重大", "high"]):
            number = 5
        elif any(word in text for word in ["中", "medium"]):
            number = 3
        elif any(word in text for word in ["低", "low"]):
            number = 2
        else:
            number = fallback
    return max(1, min(5, number))

def clean_calendar_collect_items(items, max_items):
    cleaned = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or ""
        summary = item.get("summary") or ""
        source_url = item.get("source_url") or item.get("url") or ""
        if not is_valid_collect_item(title, summary, source_url):
            continue
        key = re.sub(r"\W+", "", f"{source_url or title}".lower())[:100]
        if key in seen:
            continue
        seen.add(key)
        data = dict(item)
        data["title"] = safe_text(title, 100)
        data["summary"] = safe_text(summary, 320)
        data["source_url"] = source_url
        data["source_name"] = safe_text(data.get("source_name") or "公开信息", 60)
        data["category"] = data.get("category") or category_from_query(f"{title} {summary}")
        data["importance"] = safe_importance_value(data.get("importance"), 3)
        data["tags"] = data.get("tags") or [data["category"], "搜索"]
        cleaned.append(data)
    return cleaned[:max_items]

# ═══════════════════════════════════════════════════════════
#  Task Handlers
# ═══════════════════════════════════════════════════════════

def handle_calendar_news_collect(req):
    """Collect financial calendar events as structured news items."""
    date_text = input_value(req, "date", today_cn())
    month = input_value(req, "month", month_cn())
    max_items = int(input_value(req, "max_items", 20) or 20)
    query = input_value(req, "query", "")
    queries = [
        f"{month} A股 财经日历 重大事件 经济数据",
        f"{month} 新股申购 日历 IPO 上市",
        f"{month} 上市公司 财报披露 业绩预告 时间表",
        f"{month} 央行 货币政策 LPR 利率决议 会议",
    ]
    custom_queries = req.get("input", {}).get("queries")
    if isinstance(custom_queries, list) and custom_queries:
        queries = [str(q) for q in custom_queries if str(q).strip()]
    elif query:
        queries = [query, *queries[:3]]

    prompt = build_calendar_collect_prompt(req, date_text, month, queries, max_items)
    ai_data, ai_status = run_picoclaw_agent_json(prompt, timeout=90, tools=req.get("tools"))
    ai_items = normalize_ai_calendar_items(ai_data, date_text, max_items) if ai_data else []
    if ai_items:
        return {
            "status": "ok",
            "date": date_text,
            "month": month,
            "summary": f"已按任务 Prompt AI 采集并清洗 {len(ai_items)} 条财经日历新闻线索",
            "items": ai_items,
            "sections": [{
                "query": "AI Prompt采集",
                "source": "picoclaw-agent",
                "count": len(ai_items),
                "items": ai_items,
            }],
            "source_count": len({item.get("source_name") for item in ai_items if item.get("source_name")}),
            "analysis_mode": "agent_prompt",
            "agent_status": ai_status,
            "collected_at": now_str(),
            "warnings": [],
            "compliance_note": "仅供参考，不构成投资建议。",
        }

    items, sections = collect_items_for_queries(queries, max_per_query=5)
    items = clean_calendar_collect_items(items, max_items)
    clean_sections = []
    for section in sections:
        section_items = clean_calendar_collect_items(section.get("items") or [], 5)
        if section_items:
            data = dict(section)
            data["items"] = section_items
            data["count"] = len(section_items)
            clean_sections.append(data)
    sections = clean_sections
    summary = f"已结构化采集 {len(items)} 条 {month} 财经日历新闻线索"
    if not items:
        summary = f"未获取到 {month} 财经日历数据，请检查搜索技能或关键词配置"

    return {
        "status": "ok" if items else "partial",
        "date": date_text,
        "month": month,
        "summary": summary,
        "items": items,
        "sections": sections,
        "source_count": len({item.get("source_name") for item in items if item.get("source_name")}),
        "analysis_mode": "local_search_fallback",
        "agent_status": ai_status,
        "collected_at": now_str(),
        "warnings": [f"AI Prompt 采集未启用或失败：{ai_status}，已使用本地搜索兜底。"] if items else ["搜索结果为空或无法解析为结构化新闻。"],
        "compliance_note": "仅供参考，不构成投资建议。",
    }


def handle_calendar_summary_generate(req):
    """Generate structured calendar summary for homepage and detail page."""
    month = input_value(req, "month", month_cn())
    date_text = input_value(req, "date", today_cn())
    categories = {
        "宏观数据发布": [
            f"{month} CPI PPI 发布 时间",
            f"{month} PMI 制造业指数 公布",
            f"{month} 社会融资规模 M2 货币数据",
        ],
        "央行政策": [
            f"{month} LPR 贷款市场报价利率 公布",
            f"{month} MLF 中期借贷便利 操作 央行",
        ],
        "上市公司财报": [
            f"{month} A股 业绩预告 密集披露",
            f"{month} 上市公司 年报 半年报 披露 截止",
        ],
        "IPO与融资": [
            f"{month} 新股申购 日历 安排",
            f"{month} 可转债 发行 申购",
        ],
        "国际事件": [
            f"{month} 美联储 FOMC 议息会议",
            f"{month} 美国 CPI 非农 就业数据",
        ],
        "分红除权": [
            f"{month} A股 上市公司 分红 除权除息",
        ],
    }

    sections = []
    all_items = []
    for cat_name, queries in categories.items():
        items, _ = collect_items_for_queries(queries, max_per_query=2, timeout=45)
        if items:
            all_items.extend(items)
            sections.append({
                "title": cat_name,
                "category": category_from_query(" ".join(queries)),
                "body": "；".join([item["summary"] for item in items[:3]])[:420],
                "items": items[:5],
                "count": len(items),
            })
    total = len(all_items)

    # Build Markdown report
    md = []
    md.append(f"# 📅 {month} 财经日历摘要")
    md.append("")
    md.append(f"> 生成时间: {now_str()}")
    md.append(f"> 数据源: 百度搜索 + DuckDuckGo")
    md.append("")
    md.append("## 📊 概览")
    md.append("")
    md.append("| 类别 | 事件数 |")
    md.append("|------|--------|")
    for s in sections:
        md.append(f"| {s['title']} | {s['count']} |")
    md.append(f"| **合计** | **{total}** |")
    md.append("")
    md.append("## 📋 分类详情")
    md.append("")
    for s in sections:
        md.append(f"### {s['title']}")
        for e in s["items"]:
            md.append(f"- **{e['title']}** [{e.get('source_name','?')}]: {e['summary']}")
        md.append("")

    report_md = "\n".join(md)
    report_path = f"/root/.picoclaw/workspace/财经日历_{month}.md"
    with open(report_path, "w") as f:
        f.write(report_md)

    bullets = [
        f"{section['title']}：{section['body'][:70]}..."
        for section in sections[:3]
    ]
    return {
        "status": "ok" if sections else "partial",
        "title": f"{month} 财经日历摘要",
        "date": date_text,
        "summary": f"已生成 {month} 财经日历摘要报告，覆盖 {len(sections)} 个类别共 {total} 个事件",
        "bullets": bullets,
        "month": month,
        "generated_at": now_str(),
        "categories_count": len(sections),
        "total_events": total,
        "report_path": report_path,
        "report_markdown": report_md,
        "sections": sections,
        "sources": all_items[:12],
        "risk_factors": ["财经日历信息可能因交易所、公司公告或数据源更新而变化。"],
        "compliance_note": "仅供参考，不构成投资建议。",
        "warnings": [] if sections else ["未能检索到足够财经日历事件。"],
    }


def handle_calendar_event_extract(req):
    """Extract calendar event nodes from raw news pool."""
    event_date = input_value(req, "date", datetime.now(TZ).date().isoformat())
    raw_news = req.get("input", {}).get("raw_news") or req.get("input", {}).get("items") or []
    if not isinstance(raw_news, list):
        raw_news = []
    prompt = build_calendar_event_prompt(req, event_date, raw_news)
    ai_data, ai_status = run_picoclaw_agent_json(prompt, timeout=90, tools=req.get("tools"))
    ai_events = normalize_ai_calendar_events(ai_data, event_date) if ai_data else []
    if ai_events:
        return {
            "status": "ok",
            "date": event_date,
            "summary": f"已按任务 Prompt 从 {len(raw_news)} 条原始新闻中 AI 提炼 {len(ai_events)} 个财经日历事件节点。",
            "events": ai_events,
            "source_count": len({event.get("source_name") for event in ai_events if event.get("source_name")}),
            "analysis_mode": "agent_prompt",
            "agent_status": ai_status,
            "warnings": [],
            "compliance_note": "仅供参考，不构成投资建议。",
            "generated_at": now_str(),
        }
    events = []
    seen = set()
    for index, item in enumerate(raw_news, start=1):
        if not isinstance(item, dict):
            continue
        title = safe_text(item.get("title"), 120)
        summary = safe_text(item.get("summary"), 260)
        source_url = item.get("source_url") or item.get("url") or ""
        source_name = safe_text(item.get("source_name") or item.get("source") or "公开信息", 40)
        text = f"{title} {summary}"
        if not looks_like_calendar_event(text):
            continue
        event_title = build_event_title(title, text)
        key = re.sub(r"\W+", "", event_title.lower())[:80]
        if key in seen:
            continue
        seen.add(key)
        category = category_from_query(text)
        events.append({
            "date": item.get("date") or event_date,
            "time": normalize_event_time(item.get("time") or item.get("published_at") or "", len(events) + 1),
            "category": category,
            "title": event_title,
            "summary": build_event_summary(summary or title, source_name),
            "impact": infer_event_impact(text),
            "importance": infer_event_importance(text, index),
            "source_name": source_name,
            "source_url": source_url,
            "tags": list(dict.fromkeys([category, "日历事件", source_name]))[:6],
        })
    if not events:
        events = fallback_calendar_events(event_date, raw_news)
    return {
        "status": "ok" if events else "partial",
        "date": event_date,
        "summary": f"已从 {len(raw_news)} 条原始新闻中提炼 {len(events)} 个财经日历事件节点",
        "events": events[:12],
        "source_count": len({event.get("source_name") for event in events if event.get("source_name")}),
        "analysis_mode": "local_fallback",
        "agent_status": ai_status,
        "warnings": [f"AI Prompt 分析未启用或失败：{ai_status}，已使用本地规则兜底。"] if events else ["未能识别出足够明确的财经日历事件节点。"],
        "compliance_note": "仅供参考，不构成投资建议。",
        "generated_at": now_str(),
    }


def looks_like_calendar_event(text):
    keywords = [
        "央行", "LPR", "MLF", "降息", "加息", "利率", "美联储", "FOMC",
        "CPI", "PPI", "PMI", "非农", "社融", "M2", "GDP",
        "停火", "战争", "制裁", "关税", "峰会", "会议",
        "财报", "业绩", "分红", "回购", "公告", "交易所",
        "IPO", "新股", "申购", "上市", "解禁", "除权", "除息",
    ]
    return any(keyword.lower() in text.lower() for keyword in keywords)


def build_event_title(title, text):
    cleaned = safe_text(title, 56)
    replacements = ["操盘必读：", "财经首页 - ", "投资必读："]
    for prefix in replacements:
        cleaned = cleaned.replace(prefix, "")
    if "LPR" in text or "降息" in text or "利率" in text:
        return cleaned if "利率" in cleaned or "LPR" in cleaned else f"{cleaned}｜利率政策节点"
    if "停火" in text or "战争" in text:
        return cleaned if "停火" in cleaned or "战争" in cleaned else f"{cleaned}｜地缘政治节点"
    if "财报" in text or "业绩" in text:
        return cleaned if "财报" in cleaned or "业绩" in cleaned else f"{cleaned}｜财报披露节点"
    if "IPO" in text or "新股" in text:
        return cleaned if "IPO" in cleaned or "新股" in cleaned else f"{cleaned}｜新股日历节点"
    return cleaned or "重要财经事件节点"


def build_event_summary(summary, source_name):
    body = safe_text(summary, 210)
    if not body:
        body = "该节点可能影响市场风险偏好、行业轮动或资金面预期，需结合后续公开信息交叉验证。"
    return f"{body} 来源：{source_name}。"


def infer_event_impact(text):
    if any(word in text for word in ["降息", "宽松", "停火", "回购", "分红", "超预期"]):
        return "positive"
    if any(word in text for word in ["加息", "制裁", "战争", "低于预期", "问询", "处罚"]):
        return "negative"
    return "neutral"


def infer_event_importance(text, index):
    if any(word in text for word in ["央行", "LPR", "美联储", "FOMC", "停火", "战争", "CPI", "非农"]):
        return 5
    if any(word in text for word in ["财报", "业绩", "IPO", "交易所", "监管", "分红"]):
        return 4
    return 4 if index <= 3 else 3


def normalize_event_time(value, index):
    text = safe_text(value, 32)
    match = re.search(r"\b([01]?\d|2[0-3]):[0-5]\d\b", text)
    if match:
        hour, minute = match.group(0).split(":")
        return f"{int(hour):02d}:{minute}"
    if "盘前" in text:
        return "09:00"
    if "收盘" in text:
        return "15:00"
    fallback = ["09:00", "10:00", "11:00", "14:00", "15:00", "全天"]
    return fallback[min(index - 1, len(fallback) - 1)]


def fallback_calendar_events(event_date, raw_news):
    events = []
    for index, item in enumerate(raw_news[:5], start=1):
        if not isinstance(item, dict):
            continue
        title = safe_text(item.get("title"), 56)
        summary = safe_text(item.get("summary"), 220)
        if not title:
            continue
        events.append({
            "date": item.get("date") or event_date,
            "time": normalize_event_time(item.get("time") or "", index),
            "category": category_from_query(f"{title} {summary}"),
            "title": f"{title}｜待核验财经节点",
            "summary": build_event_summary(summary, item.get("source_name") or "公开信息"),
            "impact": "neutral",
            "importance": 3,
            "source_name": item.get("source_name") or "公开信息",
            "source_url": item.get("source_url") or "",
            "tags": ["日历事件", "待核验"],
        })
    return events


def handle_market_brief_generate(req):
    """Homepage market card: short summary."""
    date_text = input_value(req, "date", today_cn())
    market = input_value(req, "market", "A股")
    session = input_value(req, "session", "早盘")
    queries = [
        f"{date_text} {market} 大盘 {session} 资金面 政策 市场情绪",
        f"{date_text} A股 沪深 创业板 板块 资金流向",
    ]
    items, _ = collect_items_for_queries(queries, max_per_query=3)
    bullets = [item["summary"][:70] for item in items[:3]]
    while len(bullets) < 3:
        bullets.append("等待更多公开信息与盘面数据确认。")
    summary = f"{market}{session}关注资金面、政策预期与板块轮动，需观察成交额与风险偏好变化。"
    if items:
        summary = items[0]["summary"][:120]
    return standard_response(
        title=f"{date_text} {session}大盘观察",
        summary=summary,
        bullets=bullets,
        sources=items[:8],
        extra={"date": date_text, "market": market, "session": session, "source_count": len(items)},
    )


def build_market_report_prompt(req, report_date, session, markets):
    instructions = req.get("instructions") or []
    if isinstance(instructions, list):
        instructions = "\n".join([str(item) for item in instructions if str(item).strip()])
    tools = req.get("tools") or []
    tool_text = ", ".join([str(item) for item in tools if str(item).strip()]) or "由智能体自行选择合适技能"
    schema = req.get("output_schema") or {}
    return f"""你是 A 股大盘分析智能体。请完成 {report_date} {session} 的 A 股三大市场报告。

管理员任务提示词：
{instructions}

优先/允许调用的 PicoClaw 技能：{tool_text}

必须先使用行情、新闻或搜索技能取得可核验公开信息。不得编造指数点位、涨跌幅、成交额、来源或发布时间；如果当天休市或无法获得可靠盘面，请输出 market_open=false 和 closed_reason，不要伪造报告。

覆盖市场：{", ".join(markets)}。
每个市场都必须有 market、index_name、index_value、change、turnover、brief。来源至少两条，且每条均为可直接访问的新闻、公告或数据页面 URL，禁止使用搜索结果页。
章节应覆盖市场概览、沪市解读、深市解读、创业板解读、板块与资金、影响因素、后续观察、风险提示。

效率约束：最多执行 3 次工具调用或检索；优先一次获取指数数据、一次获取市场新闻、一次补充官方或数据来源。若在该限制内不能取得可靠数据，直接输出 market_open=false 和 closed_reason，不要继续循环检索。

仅输出一个可由 json.loads 解析的 JSON 对象，不要 Markdown、代码围栏或任何 JSON 前后的解释文字。JSON 字符串内若需要引号必须写为 \\"，不得出现未转义的双引号。输出必须符合以下契约：
{json.dumps(schema, ensure_ascii=False)}
"""


def handle_market_report_generate(req):
    """Generate a strict market report through the configured PicoClaw/LLM command."""
    report_date = input_value(req, "report_date", input_value(req, "date", datetime.now(TZ).date().isoformat()))
    session = input_value(req, "session", "收盘")
    markets = req.get("input", {}).get("markets") or ["沪市", "深市", "创业板"]
    markets = [str(item) for item in markets if str(item).strip()] or ["沪市", "深市", "创业板"]
    prompt = build_market_report_prompt(req, report_date, session, markets)
    # A full report can involve skill startup plus several evidence lookups.
    # Keep this configurable because model/provider latency varies widely.
    ai_data, agent_status = run_picoclaw_agent_json(
        prompt,
        timeout=configured_timeout("MARKET_REPORT_TIMEOUT_SECONDS", 240),
        tools=req.get("tools"),
    )
    if isinstance(ai_data, dict) and ai_data:
        ai_data.setdefault("report_date", report_date)
        ai_data.setdefault("session", session)
        ai_data.setdefault("generated_at", now_str())
        ai_data.setdefault("analysis_mode", "agent_prompt")
        ai_data.setdefault("agent_status", agent_status)
        ai_data.setdefault("compliance_note", "仅供参考，不构成投资建议。")
        return ai_data
    return {
        "status": "unavailable",
        "report_date": report_date,
        "session": session,
        "market_open": False,
        "closed_reason": f"PicoClaw 未返回有效结构化报告：{agent_status}",
        "analysis_mode": "agent_unavailable",
        "agent_status": agent_status,
        "warnings": ["未使用本地搜索回退发布，以避免将非结构化或不可核验内容展示到前台。"],
        "generated_at": now_str(),
    }


def handle_stock_brief_generate(req):
    """Short stock card."""
    stock_code = input_value(req, "stock_code", input_value(req, "stock", ""))
    stock_name = input_value(req, "stock_name", stock_code or "个股")
    queries = [
        f"{stock_code} {stock_name} 最新公告 新闻 业绩",
        f"{stock_code} {stock_name} 股价 资金 舆情",
    ]
    items, _ = collect_items_for_queries(queries, max_per_query=3)
    summary = items[0]["summary"][:120] if items else f"{stock_name}暂无足够公开信息生成简报。"
    return standard_response(
        title=f"{stock_name} 个股简报",
        summary=summary,
        bullets=[item["title"] for item in items[:3]],
        sources=items[:8],
        extra={"stock_code": stock_code, "stock_name": stock_name, "source_count": len(items)},
    )


def handle_stock_report_generate(req):
    """Generate a strict private stock report through the configured agent."""
    stock_code = input_value(req, "stock_code", input_value(req, "stock", ""))
    stock_name = input_value(req, "stock_name", stock_code or "个股")
    instructions = req.get("instructions") or []
    instructions = "\n".join(str(item) for item in instructions if str(item).strip()) if isinstance(instructions, list) else str(instructions)
    tools = ", ".join(str(item) for item in (req.get("tools") or []) if str(item).strip()) or "由智能体自行选择合适技能"
    schema = req.get("output_schema") or {}
    verified_data = input_value(req, "verified_data", {})
    prompt = f"""你是 A 股个股研究智能体。分析股票 {stock_name}（{stock_code}）。

管理员任务提示词：
{instructions}

允许调用的技能：{tools}

已验证的结构化数据（只能如实引用，字段 unavailable 时不得补造）：
{json.dumps(verified_data, ensure_ascii=False)}

工作顺序：先取得证据，再形成判断。优先使用交易所公告、巨潮资讯、公司正式披露、财报和可信财经媒体；社区舆情只能低权重补充。先确保至少两条直接证据页面 URL，再撰写报告。不得编造股价、财务数据、公告、来源或发布时间。

最多进行 6 次研究或检索调用；读取技能说明不计入该次数。来源 URL 必须为文章、公告详情或 PDF 页面，禁止使用搜索结果页。若仅获得两条来源但信息不足，可输出简版风险观察；若不足两条来源，输出 sources 和明确的 source_insufficient 状态，不得伪造完整报告。

输出章节按以下顺序组织：核心结论、消息与公司事件、基本面与估值、技术面与量价、资金与筹码、机构预期与行业比较、催化剂与风险、待验证事项。每项判断要区分“事实数据”“AI 判断”“待验证事项”，并在 evidence_refs 填写对应来源标题。未接入的基本面、资金、机构评级数据必须明确写“数据暂未接入”，不能用新闻推断数值。不得给出确定性收益承诺或直接买卖指令。

为保证接口稳定：summary 不超过 360 个汉字；sections 最多 5 项且每项 body 不超过 420 个汉字；sources 返回 2 至 5 项；risk_factors 最多 5 项；整个响应不超过 6000 个字符。仅输出可由 json.loads 解析的 JSON 对象，不要 Markdown、代码围栏或额外解释。输出契约：
{json.dumps(schema, ensure_ascii=False)}"""
    ai_data, agent_status = run_picoclaw_agent_json(
        prompt,
        timeout=configured_timeout("STOCK_REPORT_TIMEOUT_SECONDS", 180),
        tools=req.get("tools"),
    )
    if isinstance(ai_data, dict) and ai_data:
        ai_data["sources"] = normalize_report_sources(ai_data)
        if len(ai_data["sources"]) < 2:
            ai_data["status"] = "source_insufficient"
        ai_data.setdefault("title", f"{stock_name}（{stock_code}）个股 AI 分析报告")
        ai_data.setdefault("generated_at", now_str())
        ai_data.setdefault("analysis_mode", "agent_prompt")
        ai_data.setdefault("agent_status", agent_status)
        ai_data.setdefault("compliance_note", "仅供参考，不构成投资建议。")
        return ai_data
    return {
        "status": "unavailable", "title": f"{stock_name} 个股分析暂不可用", "summary": "智能体未返回可核验的结构化报告。",
        "sections": [], "sources": [], "risk_factors": [], "generated_at": now_str(),
        "agent_status": agent_status, "compliance_note": "仅供参考，不构成投资建议。",
    }


def handle_question_answer_generate(req):
    question = input_value(req, "question", "财经问题")
    items, _ = collect_items_for_queries([f"{question} A股 财经 解读"], max_per_query=5)
    sections = [{"title": "回答", "body": (items[0]["summary"] if items else "信息不足，建议补充问题背景。")}]
    return standard_response(
        title="财经问答草稿",
        summary=sections[0]["body"][:160],
        sections=sections,
        sources=items[:8],
        extra={"question": question},
    )


def handle_stock_screening_generate(req):
    criteria = input_value(req, "criteria", "低估值 高股息 放量")
    items, _ = collect_items_for_queries([f"A股 {criteria} 选股 量化 条件"], max_per_query=5)
    candidates = [
        {"name": item["title"][:24], "reason": item["summary"][:120], "score": max(60, 88 - index * 5)}
        for index, item in enumerate(items[:8])
    ]
    return standard_response(
        title="量化选股结果草稿",
        summary=f"根据条件“{criteria}”生成候选线索，需管理员审核后展示。",
        sections=[{"title": "候选逻辑", "body": "该结果来自公开信息检索与条件匹配，需接入行情/财务数据后进一步量化。"}],
        sources=items[:8],
        extra={"criteria": criteria, "candidates": candidates},
    )


def handle_sentiment_collect(req):
    target = input_value(req, "target", input_value(req, "stock_code", "A股"))
    items, _ = collect_items_for_queries([f"{target} 股吧 雪球 舆情 情绪 讨论"], max_per_query=8)
    return {
        "status": "ok" if items else "partial",
        "target": target,
        "summary": f"已采集 {len(items)} 条舆情线索，社区内容需降权处理。",
        "items": items,
        "sentiment_label": "neutral",
        "sentiment_score": 0,
        "collected_at": now_str(),
        "compliance_note": "舆情仅反映讨论热度和观点分化，不构成投资建议。",
    }


def handle_announcement_collect(req):
    target = input_value(req, "target", input_value(req, "stock_code", "A股"))
    items, _ = collect_items_for_queries([f"{target} 巨潮资讯 交易所 公告 分红 回购 业绩"], max_per_query=8)
    return {
        "status": "ok" if items else "partial",
        "target": target,
        "summary": f"已采集 {len(items)} 条公告线索，建议后续接入巨潮/交易所官方接口。",
        "items": items,
        "collected_at": now_str(),
        "compliance_note": "公告信息以交易所和公司正式披露为准。",
    }


def handle_email_daily_report_generate(req):
    stock = input_value(req, "stock_code", input_value(req, "stock", ""))
    base = handle_stock_brief_generate({"input": {"stock_code": stock, "stock_name": input_value(req, "stock_name", stock)}})
    base["title"] = f"{stock or '今日'} 每日邮件报告"
    base["email_subject"] = base["title"]
    return base


# ═══════════════════════════════════════════════════════════
#  Task Registry — add new handlers here
# ═══════════════════════════════════════════════════════════

TASK_REGISTRY = {
    "calendar_news_collect": handle_calendar_news_collect,
    "calendar_event_extract": handle_calendar_event_extract,
    "calendar_summary_generate": handle_calendar_summary_generate,
    "market_brief_generate": handle_market_brief_generate,
    "market_report_generate": handle_market_report_generate,
    "stock_brief_generate": handle_stock_brief_generate,
    "stock_report_generate": handle_stock_report_generate,
    "stock_analysis_report": handle_stock_report_generate,
    "question_answer_generate": handle_question_answer_generate,
    "financial_question_answer": handle_question_answer_generate,
    "stock_screening_generate": handle_stock_screening_generate,
    "stock_screening": handle_stock_screening_generate,
    "sentiment_collect": handle_sentiment_collect,
    "announcement_collect": handle_announcement_collect,
    "email_daily_report_generate": handle_email_daily_report_generate,
}


# ═══════════════════════════════════════════════════════════
#  Handler Auto-Loader — scans handlers/ for .py files
# ═══════════════════════════════════════════════════════════

HANDLERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "handlers")


def load_handlers():
    """Scan handlers/*.py and register any module with TASK_NAME + handle()."""
    loaded = {}
    if not os.path.isdir(HANDLERS_DIR):
        return loaded

    for fname in sorted(os.listdir(HANDLERS_DIR)):
        if fname.startswith("_") or not fname.endswith(".py"):
            continue
        modname = fname[:-3]  # strip .py
        try:
            spec = importlib.util.spec_from_file_location(
                f"handlers.{modname}",
                os.path.join(HANDLERS_DIR, fname)
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            task_name = getattr(mod, "TASK_NAME", None)
            handle_fn = getattr(mod, "handle", None)

            if task_name and callable(handle_fn):
                loaded[task_name] = handle_fn
                print(f"   📦 Loaded handler: {task_name} ← handlers/{fname}", flush=True)
            else:
                print(f"   ⚠️  Skipped handlers/{fname}: missing TASK_NAME or handle()", flush=True)
        except Exception as e:
            print(f"   ❌ Failed to load handlers/{fname}: {e}", flush=True)
            traceback.print_exc()

    return loaded


# Merge loaded handlers into registry (inlines take priority)
def merge_handlers():
    """Re-scan and merge handlers/ into TASK_REGISTRY. Inline handlers have priority."""
    dynamic = load_handlers()
    # Inline (TASK_REGISTRY) entries take priority over files
    for name, fn in dynamic.items():
        if name not in TASK_REGISTRY:
            TASK_REGISTRY[name] = fn
    return len(dynamic)


# ═══════════════════════════════════════════════════════════
#  HTTP Server
# ═══════════════════════════════════════════════════════════

class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        dt = now_str()
        print(f"[{dt}] {args[0]}", flush=True)

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code, data):
        body = json.dumps(data, ensure_ascii=False, indent=2)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cors()
        self.end_headers()
        self.wfile.write(body.encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {
                "status": "ok",
                "service": "picoclaw-api-bridge",
                "version": "1.0.0",
                "time": now_str(),
                "available_tasks": list(TASK_REGISTRY.keys())
            })
        elif self.path == "/tasks":
            self._json(200, {
                "tasks": list(TASK_REGISTRY.keys()),
                "count": len(TASK_REGISTRY)
            })
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/admin/reload":
            count = merge_handlers()
            self._json(200, {
                "status": "reloaded",
                "dynamic_handler_count": count,
                "total_tasks": len(TASK_REGISTRY),
                "tasks": list(TASK_REGISTRY.keys())
            })
            return

        if self.path != "/task":
            self._json(404, {"error": "POST only on /task or /admin/reload"})
            return

        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            self._json(400, {"error": "empty body"})
            return

        body = self.rfile.read(length)
        try:
            req = json.loads(body)
        except json.JSONDecodeError as e:
            self._json(400, {"error": f"invalid JSON: {e}"})
            return

        task_name = req.get("task", "")
        if task_name not in TASK_REGISTRY:
            self._json(404, {
                "error": f"unknown task '{task_name}'",
                "available": list(TASK_REGISTRY.keys())
            })
            return

        handler = TASK_REGISTRY[task_name]
        t0 = time.time()
        try:
            result = handler(req)
        except Exception as e:
            self._json(500, {"error": f"task failed: {e}"})
            return
        elapsed = (time.time() - t0) * 1000

        self._json(200, {
            "task": task_name,
            "result": result,
            "elapsed_ms": round(elapsed, 1)
        })


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), BridgeHandler)
    print(f"🚀 Picoclaw API Bridge on http://0.0.0.0:{PORT}", flush=True)
    print(f"   Health:  GET  http://localhost:{PORT}/health", flush=True)
    print(f"   Tasks:   GET  http://localhost:{PORT}/tasks", flush=True)
    print(f"   Run:     POST http://localhost:{PORT}/task", flush=True)
    print(f"   Reload:  POST http://localhost:{PORT}/admin/reload", flush=True)
    print(f"   Inline:  {list(TASK_REGISTRY.keys())}", flush=True)
    # Auto-load handlers from handlers/ directory
    count = merge_handlers()
    print(f"   Total:   {len(TASK_REGISTRY)} tasks ({count} from handlers/)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()

