from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any
from urllib.parse import urlparse


ALLOWED_BLOCK_TYPES = {"narrative", "metrics", "table", "timeline", "comparison", "risk", "watchlist"}
ALLOWED_VIEWS = {"偏积极", "中性", "偏谨慎", "证据不足"}
ALLOWED_RISKS = {"低", "中", "较高", "证据不足"}
AUDIT_KEYS = {
    "agent_raw_content", "agent_content_preserved", "agent_extensions", "raw_payload",
    "tool_evidence", "research_evidence", "_agent_meta", "_audit_payload",
    "cached_agent_evidence", "evidence_pack", "data_provenance", "mcp_research",
}

NOISE_RE = re.compile(
    r"<\s*(?:hermes_tool_evidence|untrusted_tool_result)|SKILL\.md|skill_type\s*:|"
    r"sentiment(?:Score|Analysis)|[\\\"]position[\\\"]\s*:|\\[\"']|其他(?:人|用户).*关注|相关搜索|股票论坛|股吧|"
    r"现在的股价是多少|資產負債表與現金流量|Architecture|热加载|健康检查|"
    r"(?:启动.{0,30}停止|停止.{0,30}启动)|prompt\s*(?:内容|说明|模板)|"
    r"@(?:open|close|high|low|volume|amount|pe|pb|price)@|热门股票|立即开户|添加自选|模拟交易|选股器|"
    r"\bImage\s*\d+\b|API\s*Bridge|POST\s+/task|registered\s+tasks|Full\s+market\s+reports|defaults\s+to|"
    r"返回数据结构|retrieved_entities|entity_(?:code|name|type|setcode)|\baliases\b|"
    r"/v1/rag-entity-retrieve|range\s*=\s*[\"'](?:QH|QQ)[\"']|"
    r"\$schema|JSON\s*Schema|[\"']?(?:properties|required|parameters)[\"']?\s*:|"
    r"tdx_(?:lookup_stock|quotes|kline|futures_quotes|option_t_quote)|"
    r"HERMES_(?:PASS_THROUGH_SKILLS|AGENT_CMD|SKILL_MAP)|PICOCLAW_(?:AGENT|LLM)_CMD|"
    r"API_BRIDGE_LLM_CMD|PicoClaw\s*/\s*Generic|WSL2\s+Migration|"
    r"Standard\s+Response\s+Contract|registered\s+tasks|handlers/example_hello_world|"
    r"\b(?:stdout|stdin)\b|server\.py|api-bridge/|--oneshot|"
    r"百度财经搜索\s*Skill|今日投资金融数据\s*Skill|investoday-api|"
    r"qianfan\.baidubce\.com|Authorization\s*:\s*Bearer|BAIDU_API_KEY|"
    r"(?:核心能力|API\s*信息|何时使用|典型场景|决策流程).{0,120}(?:skill|接口|Endpoint|用途|行情)",
    re.I | re.S,
)
NOISE_TITLE_RE = re.compile(
    r"^(?:比较|其他人也注意|其他用户也在关注|实时热点|热门股票|相关搜索|股票论坛|股吧|"
    r"返回数据结构|重要参数|市场范围|调用示例|参数说明|参数结构|工具说明)$",
    re.I,
)
PLACEHOLDER_RE = re.compile(
    r"等待智能体\s*MCP|公司概况将由智能体|该数据模块暂未返回可核验字段|"
    r"当前没有可直接展示的事件时间线|数据暂未接入|信息不足|报告已生成",
    re.I,
)
EMPTY_MODULE_RE = re.compile(
    r"^\s*(?:待验证\s*[：:]\s*)?(?:本次\s*MCP\s*工具结果未包含标准化资金流字段|"
    r"当前\s*MCP\s*未返回标准化资金流字段|资金数据(?:暂未接入|暂未返回可核验字段)|"
    r"财务指标(?:暂未接入|暂未返回可核验字段)|估值指标(?:暂未接入|暂未返回可核验字段)|"
    r"机构评级(?:暂未接入|暂未返回可核验字段))\s*[。.]?\s*$",
    re.I,
)
STATUS_SUMMARY_RE = re.compile(
    r"(?:已生成|已整理).{0,30}(?:事实数据报告|研究数据摘要|行情、技术|可用研究模块).{0,80}(?:待验证|待补充|缺失模块|智能体)",
    re.I | re.S,
)
FINANCE_RE = re.compile(
    r"股价|涨跌|成交|换手|市值|估值|市盈率|市净率|PE|PB|PS|营收|利润|现金流|"
    r"毛利率|净利率|ROE|负债|订单|公告|财报|业绩|行业|业务|产品|客户|股东|"
    r"机构|研报|评级|资金|筹码|融资|融券|均线|MA\d*|MACD|KDJ|RSI|BOLL|"
    r"支撑|压力|趋势|量价|催化|风险|政策|竞争|市场|产能|分红|回购|减持|增持",
    re.I,
)
FORBIDDEN_ADVICE_RE = re.compile(
    r"(?:建议|应当|应该|可以|可)?(?:立即|马上|直接)?(?:买入|卖出|清仓|满仓|加仓|减仓)|"
    r"止损价|目标价|保证收益|收益承诺|稳赚|必涨|必跌|确定上涨|确定下跌",
    re.I,
)


def _repair_text(value: Any, limit: int = 12000) -> str:
    text = str(value or "").replace("\x00", "").strip()
    if not text:
        return ""
    # Repair the common UTF-8-as-Latin-1 transport failure. Other suspicious
    # encodings are rejected by the quality gate instead of guessed.
    if any(marker in text for marker in ("Ã", "Â", "å", "ä", "æ", "ç", "è")):
        try:
            repaired = text.encode("latin1").decode("utf-8")
            if repaired.count("�") <= text.count("�"):
                text = repaired
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    text = re.sub(r"```(?:json)?", "", text, flags=re.I).replace("```", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit].strip()


def _bad_encoding(text: str) -> bool:
    if not text:
        return False
    compact = re.sub(r"\s", "", text)
    if not compact:
        return False
    if "�" in text or re.search(r"\?{5,}", text):
        return True
    cyrillic = len(re.findall(r"[\u0400-\u04ff]", text))
    private_or_control = len(re.findall(r"[\ue000-\uf8ff\u0001-\u0008\u000b\u000c\u000e-\u001f]", text))
    return cyrillic / len(compact) > 0.025 or private_or_control > 0


def _quality_reason(text: str, stock_name: str, stock_code: str, *, allow_short: bool = False) -> str | None:
    if not text or (len(text) < 8 and not allow_short):
        return "内容过短"
    if NOISE_RE.search(text):
        return "包含工具、技能或搜索页面噪声"
    if _bad_encoding(text):
        return "疑似乱码或编码损坏"
    relevant = bool((stock_name and stock_name in text) or (stock_code and stock_code in text) or FINANCE_RE.search(text))
    if not relevant and len(text) >= 20:
        return "与目标股票研究无明确关系"
    if PLACEHOLDER_RE.search(text) and len(PLACEHOLDER_RE.findall(text)) >= 2:
        return "占位内容比例过高"
    return None


def _soften_advice(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"(?:建议|应当|应该|可以|可)?(?:立即|马上|直接)?买入", "可关注积极信号能否持续确认", text)
    text = re.sub(r"(?:建议|应当|应该|可以|可)?(?:立即|马上|直接)?卖出", "应优先评估相关风险是否持续扩大", text)
    text = re.sub(r"(?:清仓|满仓|加仓|减仓)", "重新评估持仓集中度", text)
    text = re.sub(r"(?:止损价|目标价)[^，。；\n]{0,30}", "关键价格条件需结合后续走势验证", text)
    text = re.sub(r"保证收益|收益承诺|稳赚|必涨|必跌|确定上涨|确定下跌", "不确定性较高", text)
    return text


def _direct_url(value: Any) -> str:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    joined = f"{parsed.netloc.lower()}{parsed.path.lower()}"
    if any(token in joined for token in (
        "google.", "bing.com/search", "baidu.com/s", "sogou.com/web", "so.com/s", "tavily.com/search",
        "json-schema.org", "swagger.io", "openapi", "/api/schema", "/docs/schema", "example.com",
        "qianfan.baidubce.com/v2/ai_search",
    )):
        return ""
    return url


def _clean_value(value: Any, stock_name: str, stock_code: str, depth: int = 0) -> Any:
    if depth > 4:
        return None
    if isinstance(value, str):
        text = _soften_advice(_repair_text(value))
        return None if _quality_reason(text, stock_name, stock_code, allow_short=True) else text
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        result = []
        for item in value[:40]:
            cleaned = _clean_value(item, stock_name, stock_code, depth + 1)
            if cleaned not in (None, "", [], {}):
                result.append(cleaned)
        return result
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:40]:
            label = _repair_text(key, 80)
            if not label or NOISE_RE.search(label):
                continue
            cleaned = _clean_value(item, stock_name, stock_code, depth + 1)
            if cleaned not in (None, "", [], {}):
                result[label] = cleaned
        return result
    return None


def clean_sources(values: Any, stock_name: str, stock_code: str) -> list[dict[str, str]]:
    if not isinstance(values, list):
        return []
    result, seen = [], set()
    for item in values:
        if not isinstance(item, dict):
            continue
        url = _direct_url(item.get("url") or item.get("source_url") or item.get("link"))
        title = _repair_text(item.get("title") or item.get("name") or "公开信息", 180)
        if not url or url in seen or _quality_reason(title, stock_name, stock_code, allow_short=True):
            continue
        seen.add(url)
        result.append({
            "id": str(item.get("id") or f"source-{len(result) + 1}"),
            "title": title,
            "source_name": _repair_text(item.get("source_name") or item.get("source") or item.get("publisher") or "公开来源", 80),
            "url": url,
            "published_at": _repair_text(item.get("published_at") or item.get("date") or item.get("time") or "", 48),
        })
    return result[:12]


def _clean_events(values: Any, stock_name: str, stock_code: str) -> list[dict[str, Any]]:
    """Keep entity-scoped news titles intact while filtering non-report noise."""
    if not isinstance(values, list):
        return []
    events, fingerprints = [], set()
    for item in values[:40]:
        if not isinstance(item, dict):
            continue
        title = _repair_text(item.get("title") or item.get("newsTitle") or item.get("announcementTitle"), 180)
        summary = _soften_advice(_repair_text(item.get("summary") or item.get("abstract") or item.get("content"), 800))
        combined = f"{title}\n{summary}".strip()
        if not title or _bad_encoding(combined) or NOISE_RE.search(combined) or NOISE_TITLE_RE.fullmatch(title):
            continue
        # Related-news MCP responses are already scoped to the requested
        # entity. Require market relevance, not a redundant company-name
        # match, so concise headlines remain visible to the user.
        if not ((stock_name and stock_name in combined) or (stock_code and stock_code in combined) or FINANCE_RE.search(combined)):
            continue
        fingerprint = re.sub(r"\W", "", title).lower()[:140]
        if not fingerprint or fingerprint in fingerprints:
            continue
        fingerprints.add(fingerprint)
        source_url = _direct_url(item.get("source_url") or item.get("url") or item.get("link"))
        events.append({
            "date": _repair_text(item.get("date") or item.get("published_at") or item.get("publishedAt") or "待定", 48),
            "type": _repair_text(item.get("type") or "watch", 24) or "watch",
            "title": title,
            "summary": summary,
            "source_name": _repair_text(item.get("source_name") or item.get("provider") or "公开来源", 80),
            "source_url": source_url,
            "confidence": _repair_text(item.get("confidence") or ("direct" if source_url else "unverified"), 24),
        })
    return events[:12]


def _clean_blocks(raw: dict[str, Any], stock_name: str, stock_code: str) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    values = raw.get("blocks") or raw.get("report_blocks") or raw.get("sections") or []
    if isinstance(values, dict):
        values = [{"title": key, "content": value} for key, value in values.items()]
    if not isinstance(values, list):
        values = []
    accepted, rejected, fingerprints = [], [], set()
    for index, item in enumerate(values[:30]):
        if not isinstance(item, dict):
            continue
        title = _repair_text(item.get("title") or item.get("heading") or "研究要点", 80)
        content = item.get("content", item.get("body", item.get("text", item.get("summary"))))
        raw_text = json.dumps(content, ensure_ascii=False) if isinstance(content, (dict, list)) else _repair_text(content)
        reason = (
            "空模块提示，不作为研究正文展示"
            if EMPTY_MODULE_RE.fullmatch(raw_text)
            else "属于网页导航或搜索组件" if NOISE_TITLE_RE.fullmatch(title)
            else _quality_reason(f"{title}\n{raw_text}", stock_name, stock_code)
        )
        cleaned = None if reason else _clean_value(content, stock_name, stock_code)
        if cleaned in (None, "", [], {}):
            reason = reason or "清洗后没有有效内容"
        fingerprint = re.sub(r"\W", "", _repair_text(raw_text, 500)).lower()
        if not reason and fingerprint and fingerprint[:180] in fingerprints:
            reason = "与其他区块重复"
        if reason:
            rejected.append({"index": str(index), "title": title, "reason": reason})
            continue
        fingerprints.add(fingerprint[:180])
        block_type = str(item.get("type") or "narrative").lower()
        body = cleaned if isinstance(cleaned, str) else json.dumps(cleaned, ensure_ascii=False)
        accepted.append({
            "type": block_type if block_type in ALLOWED_BLOCK_TYPES else "narrative",
            "title": title,
            "content": cleaned,
            "body": body[:12000],
            "fact_items": _clean_value(item.get("fact_items") or [], stock_name, stock_code) or [],
            "analysis_items": _clean_value(item.get("analysis_items") or [], stock_name, stock_code) or [],
            "pending_items": _clean_value(item.get("pending_items") or [], stock_name, stock_code) or [],
            "evidence_refs": [_repair_text(ref, 180) for ref in (item.get("evidence_refs") or []) if _repair_text(ref, 180)][:8],
            "confidence": str(item.get("confidence") or "supported")[:24],
        })
    return accepted[:10], rejected


def _clean_research_digest(raw: dict[str, Any], stock_name: str, stock_code: str, source_titles: set[str]) -> tuple[dict[str, Any] | None, str | None]:
    """Keep the long-form report while rejecting only polluted paragraphs."""
    candidate = raw.get("research_report") or raw.get("research_digest")
    if isinstance(candidate, str):
        candidate = {"content": candidate}
    if not isinstance(candidate, dict):
        return None, None
    content = candidate.get("content") or candidate.get("body") or candidate.get("markdown") or candidate.get("text")
    if not isinstance(content, str):
        return None, "研究综述不是可展示文本"
    # Hermes can occasionally append one MCP schema, navigation fragment, or
    # malformed line after an otherwise useful final report. Treat each
    # paragraph as an independently publishable unit so that fragment does
    # not discard the completed research memo.
    paragraphs = re.split(r"\n\s*\n+", _repair_text(content, 24000))
    accepted, rejected = [], []
    for paragraph in paragraphs:
        paragraph = _soften_advice(_repair_text(paragraph, 5000))
        if not paragraph:
            continue
        reason = _quality_reason(f"{stock_name}（{stock_code}）\n{paragraph}", stock_name, stock_code, allow_short=True)
        if reason:
            rejected.append(reason)
            continue
        accepted.append(paragraph)
    content = "\n\n".join(accepted).strip()
    if len(content) < 80:
        return None, rejected[0] if rejected else "研究综述有效正文过短"
    source = str(candidate.get("source") or "agent_final").strip()
    if source not in {"agent_final", "dashboard_recovery", "evidence_recovery"}:
        source = "agent_final"
    confidence = str(candidate.get("confidence") or "supported").strip()
    if confidence not in {"supported", "partial"}:
        confidence = "supported"
    refs = candidate.get("evidence_refs") or []
    if not isinstance(refs, list):
        refs = [refs]
    return {
        "title": _repair_text(candidate.get("title") or "智能体研究综述", 80) or "智能体研究综述",
        "content": content,
        "source": source,
        "confidence": confidence,
        "evidence_refs": [_repair_text(value, 180) for value in refs if _repair_text(value, 180) in source_titles][:8],
    }, None


def _number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _indicator_text(label: str, value: Any) -> str:
    if not isinstance(value, dict):
        return f"{label} {value}"
    preferred = {
        "MACD": (("dif", "DIF"), ("dea", "DEA"), ("histogram", "柱值"), ("hist", "柱值")),
        "RSI": (("rsi6", "RSI6"), ("rsi12", "RSI12"), ("rsi24", "RSI24")),
        "KDJ": (("k", "K"), ("d", "D"), ("j", "J")),
        "BOLL": (("mid", "中轨"), ("upper", "上轨"), ("lower", "下轨")),
    }.get(label, ())
    rendered, seen_labels = [], set()
    for key, field_label in preferred:
        if field_label in seen_labels or value.get(key) in (None, ""):
            continue
        seen_labels.add(field_label)
        rendered.append(f"{field_label} {value[key]}")
    return f"{label} " + "、".join(rendered[:3]) if rendered else label


def _technical_summary(data: dict[str, Any]) -> tuple[str, str]:
    market = data.get("market_snapshot") or {}
    technical = data.get("technical") or {}
    price = _number(market.get("last_price") or market.get("current_price") or market.get("last_close") or market.get("price"))
    ma = technical.get("ma") if isinstance(technical.get("ma"), dict) else {}
    ma5 = _number(technical.get("ma5") or ma.get("5") or ma.get("ma5"))
    ma10 = _number(technical.get("ma10") or ma.get("10") or ma.get("ma10"))
    ma20 = _number(technical.get("ma20") or ma.get("20") or ma.get("ma20"))
    support = _number(technical.get("support"))
    resistance = _number(technical.get("resistance") or technical.get("pressure"))
    score, parts = 0, []
    if price is not None and ma20 is not None:
        score += 1 if price > ma20 else -1
        parts.append(f"现价位于MA20{'上方' if price > ma20 else '下方'}")
    elif price is not None:
        parts.append(f"现价为 {price:g}")
    if None not in (ma5, ma10, ma20):
        if ma5 > ma10 > ma20:
            score += 2
            parts.append("MA5/10/20 呈多头排列")
        elif ma5 < ma10 < ma20:
            score -= 2
            parts.append("MA5/10/20 呈空头排列")
        else:
            parts.append("均线交错，趋势尚未形成一致方向")
    macd = technical.get("macd") if isinstance(technical.get("macd"), dict) else {}
    dif, dea = _number(macd.get("dif")), _number(macd.get("dea"))
    histogram = _number(macd.get("histogram") if macd.get("histogram") is not None else macd.get("hist"))
    if dif is not None and dea is not None:
        if dif > dea:
            score += 1
            parts.append("MACD 的 DIF 位于 DEA 上方，当前为偏多头/金叉结构")
        elif dif < dea:
            score -= 1
            parts.append("MACD 的 DIF 位于 DEA 下方，当前为偏空头/死叉结构")
        else:
            parts.append("MACD 两线接近，需观察后续交叉方向")
        if histogram is not None:
            parts.append(f"MACD 柱值{'为正，动能偏强' if histogram > 0 else '为负，动能偏弱' if histogram < 0 else '接近零轴'}")
    kdj = technical.get("kdj") if isinstance(technical.get("kdj"), dict) else {}
    k, d = _number(kdj.get("k")), _number(kdj.get("d"))
    if k is not None and d is not None:
        if k > d:
            score += 1
            parts.append("KDJ 的 K 位于 D 上方，短周期偏强")
        elif k < d:
            score -= 1
            parts.append("KDJ 的 K 位于 D 下方，短周期偏弱")
    rsi = technical.get("rsi") if isinstance(technical.get("rsi"), dict) else {}
    rsi6 = _number(rsi.get("rsi6") if rsi.get("rsi6") is not None else rsi.get("rsi"))
    if rsi6 is not None:
        if rsi6 >= 80:
            score -= 1
            parts.append(f"RSI6 为 {rsi6:g}，处于超买区，需防范短线回撤")
        elif rsi6 <= 20:
            score += 1
            parts.append(f"RSI6 为 {rsi6:g}，处于超卖区，关注是否出现止跌确认")
        elif rsi6 >= 70:
            parts.append(f"RSI6 为 {rsi6:g}，偏高但未进入极端区")
        elif rsi6 <= 30:
            parts.append(f"RSI6 为 {rsi6:g}，偏低，短线动能仍需修复")
    boll = technical.get("boll") if isinstance(technical.get("boll"), dict) else {}
    upper, mid, lower = _number(boll.get("upper")), _number(boll.get("mid") if boll.get("mid") is not None else boll.get("middle")), _number(boll.get("lower"))
    if price is not None and any(value is not None for value in (upper, mid, lower)):
        if upper is not None and price >= upper:
            parts.append("价格接近或突破 BOLL 上轨，强势同时需留意波动放大")
        elif lower is not None and price <= lower:
            parts.append("价格接近或跌破 BOLL 下轨，弱势中关注能否收回通道")
        elif mid is not None:
            parts.append(f"价格位于 BOLL 中轨{'上方' if price > mid else '下方'}")
    volume_ratio = _number(technical.get("volume_ratio_5") if technical.get("volume_ratio_5") is not None else technical.get("volume_ratio"))
    if volume_ratio is not None:
        parts.append("量比大于 1，量能较近 5 日均量活跃" if volume_ratio > 1.2 else "量比低于 1，量能偏弱或缩量" if volume_ratio < 0.8 else "量比接近 1，量能处于常态")
    if support not in (None, "") or resistance not in (None, ""):
        parts.append(f"支撑/压力参考 {support or '未返回'}/{resistance or '未返回'}")
    trend = "偏积极" if score >= 2 else "偏谨慎" if score <= -2 else "中性"
    judgment = f"技术判断：{trend}。"
    return trend, judgment + ("；".join(parts[:8]) if parts else "技术指标证据不足，暂不形成方向性判断。")


def _build_core_summary(raw: dict[str, Any], data: dict[str, Any], stock_name: str, stock_code: str, sources: list[dict[str, str]]) -> dict[str, Any]:
    supplied = raw.get("core_summary") if isinstance(raw.get("core_summary"), dict) else {}
    technical_bias, technical_default = _technical_summary(data)
    events = data.get("event_timeline") or raw.get("event_timeline") or []
    event_titles = [_repair_text(item.get("title"), 100) for item in events if isinstance(item, dict) and _repair_text(item.get("title"), 100)]
    news_default = f"近期可核验事件包括：{'；'.join(event_titles[:2])}。" if event_titles else "近期消息证据有限，需关注公司公告和行业信息能否形成进一步验证。"
    fundamentals = data.get("fundamentals") or {}
    valuation = fundamentals.get("valuation") if isinstance(fundamentals.get("valuation"), dict) else {}
    finance_bits = []
    for key, label in (("revenue_yoy", "营收同比"), ("profit_yoy", "利润同比"), ("gross_margin", "毛利率"), ("roe", "ROE")):
        if fundamentals.get(key) not in (None, ""):
            finance_bits.append(f"{label} {fundamentals[key]}")
    for key, label in (("pe_ttm", "PE(TTM)"), ("pb", "PB")):
        if valuation.get(key) not in (None, ""):
            finance_bits.append(f"{label} {valuation[key]}")
    fundamental_default = "、".join(finance_bits[:4]) if finance_bits else "财务与估值证据不足，暂不作延伸推断。"
    supplied_view = _repair_text(supplied.get("overall_view"), 12)
    overall = supplied_view if supplied_view in ALLOWED_VIEWS else technical_bias if technical_bias != "中性" else ("中性" if finance_bits or event_titles else "证据不足")
    risk_default = "较高" if overall == "偏谨慎" else "中" if overall != "证据不足" else "证据不足"
    risk = _repair_text(supplied.get("risk_level"), 12)
    if risk not in ALLOWED_RISKS:
        risk = risk_default
    news_view = _soften_advice(_repair_text(supplied.get("news_view"), 500)) or news_default
    technical_view = _soften_advice(_repair_text(supplied.get("technical_view"), 500)) or technical_default
    fundamental_view = _soften_advice(_repair_text(supplied.get("fundamental_view"), 500)) or fundamental_default
    conclusion = _soften_advice(_repair_text(supplied.get("conclusion") or raw.get("summary"), 1200))
    conclusion_is_stock_specific = bool(
        (stock_name and stock_name in conclusion) or (stock_code and stock_code in conclusion)
    )
    if (not conclusion) or (not conclusion_is_stock_specific) or STATUS_SUMMARY_RE.search(conclusion) or _quality_reason(conclusion, stock_name, stock_code):
        conclusion = f"{stock_name}当前综合判断为{overall}。消息面方面，{news_view} 技术面方面，{technical_view}。基本面方面，{fundamental_view}"
    guidance = _clean_value(supplied.get("conditional_guidance") or [], stock_name, stock_code) or []
    if isinstance(guidance, str):
        guidance = [guidance]
    elif not isinstance(guidance, list):
        guidance = []
    if not isinstance(guidance, list) or not guidance:
        guidance = [
            "若价格趋势与成交量未形成同步确认，应优先评估波动及持仓集中度风险。",
            "可关注后续公告、业绩和行业数据能否验证当前消息与基本面判断。",
        ]
    refs = [_repair_text(value, 180) for value in (supplied.get("evidence_refs") or []) if _repair_text(value, 180)]
    if not refs:
        refs = [item["title"] for item in sources[:3]]
    return {
        "overall_view": overall,
        "conclusion": conclusion[:1400],
        "news_view": news_view[:500],
        "technical_view": technical_view[:500],
        "fundamental_view": fundamental_view[:500],
        "risk_level": risk,
        "conditional_guidance": guidance[:5],
        "evidence_refs": refs[:6],
    }


def _verified_module_blocks(data: dict[str, Any], stock_name: str) -> list[dict[str, Any]]:
    """Create compact display blocks from verified top-level modules.

    Agent-authored blocks are preferred, but they are not allowed to hide
    useful structured data when the agent returns only a partial report.
    """
    blocks: list[dict[str, Any]] = []
    market = data.get("market_snapshot") if isinstance(data.get("market_snapshot"), dict) else {}
    # Older payloads sometimes keep useful values while marking the module
    # unavailable after a provider timeout. The values themselves are the
    # authoritative signal for display; do not hide a real quote because of
    # a stale availability flag.
    has_market_values = any(
        market.get(key) not in (None, "")
        for key in ("last_price", "current_price", "last_close", "last", "price", "close", "open", "high", "low")
    )
    if market.get("available") or has_market_values:
        values = []
        for key, label in (("last_price", "现价"), ("change_percent", "涨跌幅"), ("open", "开盘"), ("high", "最高"), ("low", "最低"), ("turnover_amount", "成交额"), ("turnover_rate", "换手率")):
            if market.get(key) not in (None, ""):
                suffix = "%" if key in {"change_percent", "turnover_rate"} else ""
                values.append(f"{label} {market[key]}{suffix}")
        if values:
            blocks.append({"type": "metrics", "title": "行情快照", "content": "；".join(values), "confidence": "verified"})

    technical = data.get("technical") if isinstance(data.get("technical"), dict) else {}
    has_technical_values = any(
        technical.get(key) not in (None, "", [], {})
        for key in ("ma", "ma5", "ma10", "ma20", "macd", "rsi", "kdj", "boll", "support", "resistance", "volume_ratio_5", "candles")
    )
    if technical.get("available") or has_technical_values:
        values = []
        ma = technical.get("ma") if isinstance(technical.get("ma"), dict) else {}
        if ma:
            values.append(f"MA5/10/20 {ma.get('5', '--')}/{ma.get('10', '--')}/{ma.get('20', '--')}")
        for key, label in (("macd", "MACD"), ("rsi", "RSI"), ("kdj", "KDJ"), ("boll", "BOLL")):
            value = technical.get(key)
            if value not in (None, "", [], {}):
                values.append(_indicator_text(label, value))
        for key, label in (("support", "支撑"), ("resistance", "压力"), ("volume_ratio_5", "5日量比")):
            value = technical.get(key)
            if value not in (None, "", [], {}):
                values.append(f"{label} {value}")
        if values:
            _, interpretation = _technical_summary(data)
            blocks.append({"type": "metrics", "title": "技术与量价", "content": f"{stock_name}：" + "；".join(values) + "。" + interpretation, "confidence": "verified"})

    fundamentals = data.get("fundamentals") if isinstance(data.get("fundamentals"), dict) else {}
    valuation = fundamentals.get("valuation") if isinstance(fundamentals.get("valuation"), dict) else (data.get("valuation") if isinstance(data.get("valuation"), dict) else {})
    has_fundamental_values = any(
        fundamentals.get(key) not in (None, "", [], {})
        for key in ("revenue_yoy", "profit_yoy", "gross_margin", "operating_margin", "net_margin", "roe", "roa", "roic", "profitability", "growth", "strength")
    )
    has_valuation_values = any(
        valuation.get(key) not in (None, "", [], {})
        for key in ("pe_ttm", "pe_forward", "pb", "ps_ttm", "peg", "ev_ebitda", "dividend_yield")
    )
    if fundamentals.get("available") or valuation.get("available") or has_fundamental_values or has_valuation_values:
        values = []
        for key, label, suffix in (("revenue_yoy", "营收同比", "%"), ("profit_yoy", "利润同比", "%"), ("gross_margin", "毛利率", "%"), ("net_margin", "净利率", "%"), ("roe", "ROE", "%")):
            if fundamentals.get(key) not in (None, ""):
                values.append(f"{label} {fundamentals[key]}{suffix}")
        for key, label in (("pe_ttm", "PE(TTM)"), ("pe_forward", "预测PE"), ("pb", "PB"), ("ps_ttm", "PS"), ("ev_ebitda", "EV/EBITDA")):
            if valuation.get(key) not in (None, ""):
                values.append(f"{label} {valuation[key]}")
        if values:
            blocks.append({"type": "metrics", "title": "基本面与估值", "content": "；".join(values), "confidence": "verified"})

    score_values = []
    score = fundamentals.get("score") if isinstance(fundamentals.get("score"), dict) else {}
    for key, label in (("financeScore", "财务评分"), ("financeScoreAvg", "财务评分行业均值"), ("industryScore", "行业评分"), ("industryScoreAvg", "行业评分行业均值")):
        if score.get(key) not in (None, ""):
            score_values.append(f"{label} {score[key]}")
    profile_score = (data.get("company_profile") or {}).get("composite_score") if isinstance(data.get("company_profile"), dict) else None
    if profile_score not in (None, ""):
        score_values.insert(0, f"综合评分 {profile_score}")
    if score_values:
        blocks.append({"type": "metrics", "title": "研究评分与行业位置", "content": f"{stock_name}：" + "；".join(score_values) + "。评分为数据服务的相对研究指标，仅作信息参考。", "confidence": "verified"})

    profile = data.get("company_profile") if isinstance(data.get("company_profile"), dict) else {}
    if profile.get("available"):
        field_map = (
            ("公司介绍", "公司介绍"), ("company_intro", "公司介绍"),
            ("主营业务", "主营业务"), ("major_business", "主营业务"),
            ("核心产品", "核心产品"), ("products", "核心产品"),
            ("industry", "所属行业"), ("所属行业", "所属行业"),
            ("market", "市场"), ("董事长", "董事长"), ("法定代表人", "法定代表人"),
        )
        values, labels = [], set()
        for key, label in field_map:
            value = profile.get(key)
            if value not in (None, "", [], {}) and label not in labels:
                values.append(f"{label} {str(value)[:900]}")
                labels.add(label)
        if values:
            blocks.append({"type": "narrative", "title": "公司概况", "content": f"{stock_name}：" + "；".join(values), "confidence": "verified"})

    institutional = data.get("institutional_view") if isinstance(data.get("institutional_view"), dict) else {}
    reports = institutional.get("latest_reports") or institutional.get("recent_ratings") or []
    if institutional.get("available") and reports:
        values = [f"已取得 {len(reports)} 条机构观点记录"]
        for item in reports[:3]:
            if isinstance(item, dict):
                rating = item.get("rating") or item.get("investRatingChg")
                if rating not in (None, ""):
                    values.append(f"评级记录 {rating}")
        blocks.append({"type": "narrative", "title": "机构观点", "content": "；".join(values) + "。历史机构观点仅供参考，不代表网站预测。", "confidence": "verified"})
    return blocks


def publish_stock_report(raw_value: Any, verified_data: dict[str, Any], stock_name: str, stock_code: str, *, skills_requested: list[str] | None = None) -> dict[str, Any]:
    raw = raw_value if isinstance(raw_value, dict) else {}
    raw_sources = raw.get("sources") if isinstance(raw.get("sources"), list) else []
    verified_sources = verified_data.get("sources") if isinstance(verified_data.get("sources"), list) else []
    sources = clean_sources(raw_sources + verified_sources, stock_name, stock_code)
    blocks, rejected = _clean_blocks(raw, stock_name, stock_code)
    research_digest, digest_rejection = _clean_research_digest(raw, stock_name, stock_code, {item["title"] for item in sources})
    # Agent prose and verified modules serve different purposes. A readable
    # technical block must not suppress a separately verified F10 company
    # profile, financial metrics, or institutional record on the private
    # report's second publication pass.
    block_text = "\n".join(
        str(item.get("body") or item.get("content") or "")
        for item in blocks
        if isinstance(item, dict)
    )
    verified_candidates = _verified_module_blocks(verified_data, stock_name)
    existing_block_titles = {str(item.get("title") or "").strip() for item in blocks if isinstance(item, dict)}
    missing_verified_module = any(
        str(candidate.get("title") or "").strip() not in existing_block_titles
        for candidate in verified_candidates
    )
    persisted_report = bool(
        raw.get("report_mode")
        or raw.get("agent_status")
        or raw.get("agent_request_id")
        or raw.get("data_provenance")
        or raw.get("evidence_pack")
    )
    needs_verified_supplement = (
        not blocks
        or (persisted_report and missing_verified_module)
        or bool(PLACEHOLDER_RE.search(block_text))
        or str(raw.get("report_mode") or "") == "verified_data_fallback"
        # A timeout can leave several generic fallback sections while losing
        # richer normalized facts. Re-add only data already verified locally.
        or str(raw.get("report_mode") or "") == "partial"
        or str(raw.get("agent_status") or "").lower().startswith("hermes_timeout")
    )
    if needs_verified_supplement and len(blocks) < 10:
        existing_titles = existing_block_titles
        for candidate in verified_candidates:
            cleaned = _clean_value(candidate["content"], stock_name, stock_code)
            if cleaned not in (None, "", [], {}):
                candidate["content"] = cleaned
                candidate["body"] = cleaned if isinstance(cleaned, str) else json.dumps(cleaned, ensure_ascii=False)
                candidate["fact_items"] = []
                candidate["analysis_items"] = []
                candidate["pending_items"] = []
                candidate["evidence_refs"] = []
                if candidate["title"] in existing_titles:
                    # Replace early fallback prose such as "MA、MACD 已计算"
                    # with the current detailed verified figures. Do not
                    # replace substantive agent-authored research blocks.
                    for index, existing in enumerate(blocks):
                        if str(existing.get("title") or "").strip() != candidate["title"]:
                            continue
                        old_body = str(existing.get("body") or existing.get("content") or "")
                        generic_fallback = (
                            "事实数据：" in old_body
                            or "已接入" in old_body
                            or "已由网站基于 OHLCV 计算" in old_body
                            or (stock_name and stock_name not in old_body and stock_name in str(candidate["body"]))
                        )
                        if generic_fallback:
                            blocks[index] = candidate
                        break
                else:
                    blocks.append(candidate)
                    existing_titles.add(candidate["title"])
    events = _clean_events((raw.get("event_timeline") or []) + (verified_data.get("event_timeline") or []), stock_name, stock_code)
    if events:
        # Events are rendered once in the dedicated timeline. The evidence
        # recovery blocks otherwise repeat the same titles and summaries.
        event_block_titles = re.compile(r"^(?:消息(?:与事件|、风险与待验证)|近期公告与行业事件|重要事件与观察节点)$")
        blocks = [item for item in blocks if not event_block_titles.fullmatch(str(item.get("title") or "").strip())]
    catalysts = _clean_value(raw.get("catalysts") or [], stock_name, stock_code) or []
    risks = _clean_value(raw.get("risk_factors") or [], stock_name, stock_code) or []
    core = _build_core_summary(raw, {**verified_data, "event_timeline": events}, stock_name, stock_code, sources)
    summary = core["conclusion"]
    warnings = []
    if rejected:
        warnings.append(f"已拦截 {len(rejected)} 个不符合发布质量要求的区块")
    if digest_rejection:
        warnings.append("研究综述未通过发布质量校验")
    if not sources:
        warnings.append("未取得可直接访问的来源链接")
    source_coverage = "sufficient" if len(sources) >= 2 else "limited"
    if source_coverage == "limited":
        warnings.append("来源覆盖有限：当前直接来源不足 2 条")
    meaningful = len(blocks) + min(len(events), 3) + min(len(sources), 3)
    score = max(25, min(100, 55 + meaningful * 6 - len(rejected) * 5 - (10 if not sources else 0)))
    fallback_path = "none" if blocks else "verified_data"
    return {
        "title": _repair_text(raw.get("title") or f"{stock_name}（{stock_code}）个股研究报告", 160),
        "summary": summary,
        "core_summary": core,
        "blocks": blocks,
        "report_blocks": blocks,
        "sections": [{"title": item["title"], "body": item["body"], "evidence_refs": item["evidence_refs"]} for item in blocks],
        "risk_factors": risks[:8],
        "event_timeline": events[:12],
        "catalysts": catalysts[:10],
        "chart_annotations": _clean_value(raw.get("chart_annotations") or [], stock_name, stock_code) or [],
        # Keep the old name for existing histories and review contexts. New
        # clients use research_report as the primary, full-width report body.
        "research_report": research_digest,
        "research_digest": research_digest,
        "sources": sources,
        "source_coverage": source_coverage,
        "quality": {"score": score, "publishable": bool(blocks or verified_data), "rejected_blocks": rejected, "rejected_digest": digest_rejection, "warnings": warnings},
        "diagnostics": {
            "skills_requested": list(dict.fromkeys(skills_requested or [])),
            "skills_used": [],
            "providers_used": sorted({str((verified_data.get(key) or {}).get("provider")) for key in ("market_snapshot", "technical", "company_profile", "fundamentals", "capital_flow", "institutional_view") if isinstance(verified_data.get(key), dict) and (verified_data.get(key) or {}).get("provider")}),
            "stage_durations_ms": {}, "token_usage": {}, "fallback_path": fallback_path,
        },
    }


def sanitize_public_stock_report(payload: dict[str, Any]) -> dict[str, Any]:
    public = deepcopy(payload)
    for key in AUDIT_KEYS:
        public.pop(key, None)
    # V3 raw-final reports intentionally preserve the terminal assistant
    # answer. The browser renderer escapes Markdown-derived HTML; publication
    # must not rewrite, shorten, or reconstruct this primary report body.
    if public.get("report_mode") == "v3_agent_final_raw":
        report = public.get("research_report") if isinstance(public.get("research_report"), dict) else {}
        content = report.get("content") if isinstance(report.get("content"), str) else ""
        if content:
            public["research_report"] = report
            public["research_digest"] = report
        public["sections"] = []
        public["blocks"] = []
        public["report_blocks"] = []
        public["risk_factors"] = []
        public["event_timeline"] = []
        public["catalysts"] = []
        public["sources"] = []
        public["chart_annotations"] = []
        public["quality"] = {"score": 100, "publishable": bool(content), "rejected_blocks": [], "warnings": []}
        public.pop("diagnostics", None)
        return public
    stock = public.get("stock") if isinstance(public.get("stock"), dict) else {}
    stock_name = str(stock.get("stock_name") or "该股票")
    stock_code = str(stock.get("stock_code") or "")
    published = publish_stock_report(public, public, stock_name, stock_code)
    for key in ("title", "summary", "core_summary", "blocks", "report_blocks", "sections", "risk_factors", "event_timeline", "catalysts", "sources", "source_coverage", "quality", "chart_annotations", "research_report", "research_digest"):
        public[key] = published[key]
    # Rejection samples can contain the exact polluted text they describe.
    # Keep them in the administrator audit payload, not in member responses.
    public["quality"]["rejected_blocks"] = []
    public["quality"].pop("rejected_digest", None)
    # Diagnostics are administrator-only even when old payloads happened to
    # store them alongside the report.
    public.pop("diagnostics", None)
    return public
