from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import datetime
from typing import Any

import httpx

from app.services.market_chart_service import market_chart_service


class StockDataService:
    """Normalize verified stock price data for both the report worker and UI.

    Financial statements, capital flow and analyst consensus deliberately remain
    unavailable until their licensed providers are configured. This prevents the
    research agent from filling those fields with inferred values.
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._symbol_cache: dict[str, tuple[float, tuple[str, str]]] = {}
        self._company_profile_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._tushare_profile_cooldown_until = 0.0

    # Keep a small offline alias map for the names most commonly used by the
    # site. Name lookup must still work when the external suggest service is
    # unavailable (for example, while the local proxy is being restarted).
    _LOCAL_ALIASES = {
        "贵州茅台": ("600519", "贵州茅台"),
        "平安银行": ("000001", "平安银行"),
        "宁德时代": ("300750", "宁德时代"),
        "恒立液压": ("601100", "恒立液压"),
        "中国核电": ("601985", "中国核电"),
        "中科飞测": ("688361", "中科飞测"),
    }

    async def resolve_stock(self, value: str) -> tuple[str, str]:
        """Resolve a user-entered A-share name to a canonical six-digit code."""
        text = str(value or "").strip()
        normalized = re.sub(r"[\s\-_.（）()]+", "", text).upper()
        if not normalized or len(normalized) > 24:
            raise ValueError("请输入有效的股票代码或名称")
        # Accept common inputs such as `sh600519`, `600519.SH`, or
        # `中科飞测 688361` without sending them to name suggestion lookup.
        code_match = re.search(r"(?<!\d)(\d{6})(?!\d)", normalized)
        if code_match:
            code = code_match.group(1)
            local_name = next((name for local_code, name in self._LOCAL_ALIASES.values() if local_code == code), "")
            cached = self._symbol_cache.get(code)
            if cached and time.monotonic() - cached[0] < 3600:
                return cached[1]
            try:
                quote = await self._fetch_quote_eastmoney(code)
                resolved_name = str(quote.get("stock_name") or "").strip()
            except Exception:
                resolved_name = ""
            chosen = (code, resolved_name or local_name or (text if not text.isdigit() else code))
            self._symbol_cache[code] = (time.monotonic(), chosen)
            return chosen
        if normalized in self._LOCAL_ALIASES:
            chosen = self._LOCAL_ALIASES[normalized]
            self._symbol_cache[normalized] = (time.monotonic(), chosen)
            return chosen
        cached = self._symbol_cache.get(normalized)
        if cached and time.monotonic() - cached[0] < 3600:
            return cached[1]
        candidates = await self._fetch_name_candidates(text)
        exact = [item for item in candidates if item[1].upper().replace(" ", "") == normalized.replace(" ", "")]
        chosen = exact[0] if len(exact) == 1 else (candidates[0] if len(candidates) == 1 else None)
        if not chosen:
            raise ValueError("未能唯一识别该股票，请输入 6 位代码或更完整的股票名称")
        self._symbol_cache[normalized] = (time.monotonic(), chosen)
        return chosen

    async def _fetch_name_candidates(self, text: str) -> list[tuple[str, str]]:
        """Resolve names through independent public suggestion providers.

        The site must remain usable while one provider, or the local proxy,
        is unavailable. Each provider is only used for name-to-code lookup;
        market facts still come from the normal verified quote/data pipeline.
        """
        candidates: list[tuple[str, str]] = []
        headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}
        try:
            async with httpx.AsyncClient(timeout=5, headers=headers) as client:
                response = await client.get(
                    "https://searchapi.eastmoney.com/api/suggest/get",
                    params={"input": text, "type": "14", "token": "1"},
                )
                response.raise_for_status()
                data = response.json().get("QuotationCodeTable", {}).get("Data", [])
                candidates.extend(
                    (str(item.get("Code") or "").strip(), str(item.get("Name") or "").strip())
                    for item in data
                    if str(item.get("Code") or "").strip().isdigit()
                    and len(str(item.get("Code") or "").strip()) == 6
                    and str(item.get("Name") or "").strip()
                )
        except (httpx.HTTPError, AttributeError, ValueError, TypeError):
            pass

        if candidates:
            return self._unique_candidates(candidates)

        # Sina's legacy suggestion endpoint is useful as a lightweight
        # fallback and commonly remains reachable when Eastmoney is blocked.
        try:
            async with httpx.AsyncClient(timeout=5, headers=headers) as client:
                response = await client.get(
                    "https://suggest3.sinajs.cn/suggest/type=11,12,13,14,15",
                    params={"key": text},
                )
                response.raise_for_status()
                raw = response.content.decode("gb18030", errors="ignore")
                for entry in raw.split(";"):
                    fields = [item.strip().strip('\\"') for item in entry.split(",")]
                    code_index = next((index for index, item in enumerate(fields) if re.fullmatch(r"[036]\d{5}", item)), None)
                    if code_index is not None and fields[0]:
                        candidates.append((fields[code_index], fields[0]))
        except (httpx.HTTPError, AttributeError, UnicodeError, ValueError, TypeError):
            pass

        if candidates:
            return self._unique_candidates(candidates)

        # Tencent's response is plain text and has varied slightly over time,
        # so parse only six-digit codes and the nearest non-empty label.
        try:
            async with httpx.AsyncClient(timeout=5, headers=headers) as client:
                response = await client.get("https://smartbox.gtimg.cn/s3/", params={"q": text, "t": "all"})
                response.raise_for_status()
                raw = response.content.decode("utf-8", errors="ignore")
                for code, name in re.findall(r"(?:sh|sz)?(\d{6})[^,|;]*[,|]([^,|;]+)", raw, flags=re.I):
                    label = name.strip().strip('\\"')
                    if label:
                        candidates.append((code, label))
        except (httpx.HTTPError, AttributeError, UnicodeError, ValueError, TypeError):
            pass
        return self._unique_candidates(candidates)

    @staticmethod
    def _unique_candidates(candidates: list[tuple[str, str]]) -> list[tuple[str, str]]:
        seen: set[str] = set()
        result: list[tuple[str, str]] = []
        for code, name in candidates:
            if code in seen or not code.isdigit() or len(code) != 6 or not name:
                continue
            seen.add(code)
            result.append((code, name[:40]))
        return result

    @staticmethod
    def _ts_code(code: str) -> str:
        return f"{code}.SH" if code.startswith("6") else f"{code}.SZ"

    @staticmethod
    def _eastmoney_secid(code: str) -> str:
        return f"1.{code}" if code.startswith("6") else f"0.{code}"

    async def get_research_data(self, stock_code: str, stock_name: str = "") -> dict[str, Any]:
        code = str(stock_code).strip().upper()
        settings = market_chart_service.get_settings()
        cache_key = f"{settings['stock_research_provider']}:{settings['mcp_source']}:{code}"
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < market_chart_service.get_settings()["cache_seconds"]:
            return {**cached[1], "cached": True}
        if not code.isdigit() or len(code) != 6:
            return self._empty(code, stock_name, "仅支持 6 位 A 股代码获取结构化行情数据。")
        try:
            if settings["stock_research_provider"] == "tushare":
                try:
                    candles = await self._fetch_tushare(code)
                    provider = "tushare"
                except Exception:
                    if not settings["stock_public_fallback_enabled"]:
                        raise
                    candles = await self._fetch_eastmoney(code)
                    provider = "eastmoney"
            else:
                try:
                    candles = await self._fetch_eastmoney(code)
                    provider = "eastmoney"
                except Exception:
                    if not settings["stock_public_fallback_enabled"]:
                        raise
                    candles = await self._fetch_tencent(code)
                    provider = "tencent"
        except Exception as exc:
            return self._empty(code, stock_name, f"行情数据暂不可用：{str(exc)[:120]}")
        if len(candles) < 22:
            return self._empty(code, stock_name, "行情序列不足，暂不计算技术指标。")
        quote = {}
        try:
            quote = await self._fetch_quote_eastmoney(code)
        except Exception:
            quote = {}
        if settings["stock_research_provider"] == "tushare":
            try:
                company_profile = await self._fetch_company_profile(code)
            except Exception:
                company_profile = {"available": False, "reason": "公司概况数据暂未接入授权源。"}
            fundamentals = await self._fetch_fundamentals(code)
            valuation = await self._fetch_valuation(code)
            capital_flow = await self._fetch_capital_flow(code)
        elif settings["stock_research_provider"] == "agent_mcp":
            reason = f"等待智能体 MCP（{settings['mcp_source']}）补充可核验数据。"
            # MCP research is useful for announcements, industry context and
            # authorised views, but it must not be the only route to basic
            # financial fields. When a configured MCP is slow or its report
            # session times out, use the already configured Tushare account as
            # a field-level fallback. MCP remains the selected primary source;
            # it can still replace these values later when it returns data.
            if settings["stock_a_data_fallback_enabled"] and market_chart_service._tushare_token():
                profile_result, fundamentals, valuation, capital_flow = await asyncio.gather(
                    self._fetch_company_profile(code),
                    self._fetch_fundamentals(code),
                    self._fetch_valuation(code),
                    self._fetch_capital_flow(code),
                    return_exceptions=True,
                )
                company_profile = (
                    profile_result
                    if isinstance(profile_result, dict)
                    else self._unavailable(f"Tushare 公司概况暂不可用：{profile_result.__class__.__name__}")
                )
                for name, value in (
                    ("fundamentals", fundamentals),
                    ("valuation", valuation),
                    ("capital_flow", capital_flow),
                ):
                    if not isinstance(value, dict):
                        fallback = self._unavailable(f"Tushare {name} 暂不可用：{value.__class__.__name__}")
                        if name == "fundamentals":
                            fundamentals = fallback
                        elif name == "valuation":
                            valuation = fallback
                        else:
                            capital_flow = fallback
            else:
                company_profile = self._unavailable(reason)
                fundamentals = self._unavailable(reason)
                valuation = self._unavailable(reason)
                capital_flow = self._unavailable(reason)
        else:
            reason = "公开行情源只提供行情与技术指标；财务、资金等需切换 Tushare 或智能体 MCP。"
            company_profile = self._unavailable(reason)
            fundamentals = self._unavailable(reason)
            valuation = self._unavailable(reason)
            capital_flow = self._unavailable(reason)
        payload = self._build_payload(code, stock_name, provider, candles, company_profile, fundamentals, valuation, capital_flow)
        if quote:
            payload["market_snapshot"].update({key: value for key, value in quote.items() if value not in (None, "")})
            payload["market_snapshot"]["available"] = payload["market_snapshot"].get("last_price") is not None
            current_valuation = payload["fundamentals"].get("valuation") or {}
            if not current_valuation.get("available"):
                quote_valuation = {
                    "available": True,
                    "provider": quote.get("provider") or "eastmoney_quote",
                    "data_as_of": quote.get("data_as_of"),
                    "pe_ttm": quote.get("pe_ttm"),
                    "pb": quote.get("pb"),
                }
                if any(quote_valuation.get(key) is not None for key in ("pe_ttm", "pb")):
                    payload["fundamentals"]["valuation"] = quote_valuation
        if settings["stock_research_provider"] == "agent_mcp":
            payload["mcp_research"] = {"enabled": True, "source": settings["mcp_source"], "note": "由当前智能体优先调用该 MCP 补充公告、行业与事件证据；数值字段仍需可核验数据源确认。"}
            payload["data_modules"]["events"] = "agent_mcp"
        self._cache[cache_key] = (time.monotonic(), payload)
        return {**payload, "cached": False}

    async def get_chart_data(self, stock_code: str, stock_name: str = "") -> dict[str, Any]:
        """Return only the local facts required by the V3 chart workspace.

        V3 deliberately leaves company, finance, news, and event research to
        the single Hermes session. Fetching those provider modules here used
        to delay task creation and duplicated work the agent was asked to do.
        """
        code = str(stock_code).strip().upper()
        settings = market_chart_service.get_settings()
        cache_key = f"chart:{settings['stock_research_provider']}:{code}"
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < settings["cache_seconds"]:
            return {**cached[1], "cached": True}
        if not code.isdigit() or len(code) != 6:
            return self._empty(code, stock_name, "仅支持 6 位 A 股代码获取行情图表。")
        try:
            if settings["stock_research_provider"] == "tushare":
                try:
                    candles = await self._fetch_tushare(code)
                    provider = "tushare"
                except Exception:
                    if not settings["stock_public_fallback_enabled"]:
                        raise
                    candles = await self._fetch_eastmoney(code)
                    provider = "eastmoney"
            else:
                try:
                    candles = await self._fetch_eastmoney(code)
                    provider = "eastmoney"
                except Exception:
                    if not settings["stock_public_fallback_enabled"]:
                        raise
                    candles = await self._fetch_tencent(code)
                    provider = "tencent"
        except Exception as exc:
            return self._empty(code, stock_name, f"行情数据暂不可用：{str(exc)[:120]}")
        if len(candles) < 22:
            return self._empty(code, stock_name, "行情序列不足，暂不计算技术指标。")
        payload = self._build_payload(code, stock_name, provider, candles)
        try:
            quote = await self._fetch_quote_eastmoney(code)
        except Exception:
            quote = {}
        if quote:
            payload["market_snapshot"].update({key: value for key, value in quote.items() if value not in (None, "")})
            payload["market_snapshot"]["available"] = payload["market_snapshot"].get("last_price") is not None
        self._cache[cache_key] = (time.monotonic(), payload)
        return {**payload, "cached": False}

    async def get_chart(self, stock_code: str, period: str = "day") -> dict[str, Any]:
        if period == "day":
            data = await self.get_chart_data(stock_code)
            return {"period": "day", "available": bool(data.get("technical", {}).get("available")), "technical": data.get("technical"), "reason": data.get("technical", {}).get("reason", "")}
        code = str(stock_code).strip().upper()
        if not code.isdigit() or len(code) != 6:
            return {"period": "intraday", "available": False, "reason": "仅支持 6 位 A 股代码获取分时数据。"}
        try:
            points, provider, data_as_of = await self._fetch_intraday_eastmoney(code)
        except Exception:
            try:
                points, provider, data_as_of = await self._fetch_intraday_tencent(code)
            except Exception as exc:
                return {"period": "intraday", "available": False, "reason": f"分时数据暂不可用：{str(exc)[:120]}"}
        return {"period": "intraday", "available": bool(points), "points": points, "provider": provider, "data_as_of": data_as_of}

    async def _fetch_eastmoney(self, code: str) -> list[dict[str, Any]]:
        params = {
            "secid": self._eastmoney_secid(code), "klt": "101", "fqt": "1", "lmt": "120", "end": "20500101",
            "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        }
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://push2his.eastmoney.com/api/qt/stock/kline/get", params=params)
            response.raise_for_status()
        rows = (response.json().get("data") or {}).get("klines") or []
        candles = []
        for row in rows:
            fields = str(row).split(",")
            if len(fields) < 9:
                continue
            try:
                candles.append({"date": fields[0], "open": float(fields[1]), "close": float(fields[2]), "high": float(fields[3]), "low": float(fields[4]), "volume": float(fields[5]), "amount": float(fields[6]), "change_percent": float(fields[8])})
            except ValueError:
                continue
        if not candles:
            raise RuntimeError("东方财富未返回有效日 K 数据")
        return candles

    async def _fetch_quote_eastmoney(self, code: str) -> dict[str, Any]:
        """Fetch a compact quote separately from the historical K-line call."""
        params = {
            "secid": self._eastmoney_secid(code),
            "fields": "f43,f44,f45,f46,f47,f48,f57,f58,f116,f162,f167,f169,f170",
        }
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://push2.eastmoney.com/api/qt/stock/get", params=params)
            response.raise_for_status()
            data = (response.json().get("data") or {})
        def number(key: str) -> float | None:
            value = data.get(key)
            try:
                return float(value) if value not in (None, "", "-") else None
            except (TypeError, ValueError):
                return None
        raw_last = number("f43")
        last = raw_last / 100 if raw_last is not None else None
        if last is None or last <= 0:
            return {}
        return {
            "last_price": last,
            "change_percent": number("f170") / 100 if number("f170") is not None else None,
            "open": number("f46") / 100 if number("f46") is not None else None,
            "high": number("f44") / 100 if number("f44") is not None else None,
            "low": number("f45") / 100 if number("f45") is not None else None,
            "volume_shares": number("f47"),
            "turnover_amount": number("f48"),
            "market_cap": number("f116"),
            "pe_ttm": number("f162"),
            "pb": number("f167"),
            "stock_code": str(data.get("f57") or ""),
            "stock_name": str(data.get("f58") or ""),
            "provider": "eastmoney_quote",
            "data_as_of": datetime.now().date().isoformat(),
        }

    async def _fetch_tushare(self, code: str) -> list[dict[str, Any]]:
        token = market_chart_service._tushare_token()
        if not token:
            raise RuntimeError("尚未配置 Tushare Pro Token")
        body = {"api_name": "daily", "token": token, "params": {"ts_code": self._ts_code(code)}, "fields": "ts_code,trade_date,open,high,low,close,pre_close,vol,amount,pct_chg"}
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://api.tushare.pro", json=body)
            response.raise_for_status()
        payload = response.json()
        if payload.get("code", 0) != 0:
            raise RuntimeError(str(payload.get("msg") or "Tushare 日线请求失败"))
        fields = payload.get("data", {}).get("fields", [])
        candles = []
        for row in payload.get("data", {}).get("items", [])[:120]:
            item = dict(zip(fields, row))
            try:
                trade_date = str(item["trade_date"])
                candles.append({"date": f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}", "open": float(item["open"]), "close": float(item["close"]), "high": float(item["high"]), "low": float(item["low"]), "volume": float(item.get("vol") or 0), "amount": float(item.get("amount") or 0), "change_percent": float(item.get("pct_chg") or 0)})
            except (KeyError, TypeError, ValueError):
                continue
        return list(reversed(candles))

    async def _fetch_tencent(self, code: str) -> list[dict[str, Any]]:
        symbol = ("sh" if code.startswith("6") else "sz") + code
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get", params={"param": f"{symbol},day,,,120,qfq"})
            response.raise_for_status()
        data = response.json().get("data") or {}
        rows = ((data.get(symbol) or {}).get("qfqday") or (data.get(symbol) or {}).get("day") or [])
        candles = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            try:
                candles.append({"date": str(row[0]), "open": float(row[1]), "close": float(row[2]), "high": float(row[3]), "low": float(row[4]), "volume": float(row[5]), "amount": 0, "change_percent": 0})
            except (TypeError, ValueError):
                continue
        for index in range(1, len(candles)):
            previous = candles[index - 1]["close"]
            candles[index]["change_percent"] = round((candles[index]["close"] - previous) / previous * 100, 3) if previous else 0
        if not candles:
            raise RuntimeError("腾讯财经未返回有效日 K 数据")
        return candles

    async def _fetch_intraday_eastmoney(self, code: str) -> tuple[list[dict[str, Any]], str, str]:
        params = {"secid": self._eastmoney_secid(code), "ndays": "1", "iscr": "0", "iscca": "0", "fields1": "f1,f2,f3,f4,f5,f6,f7,f8", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58"}
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://push2his.eastmoney.com/api/qt/stock/trends2/get", params=params)
            response.raise_for_status()
        data = response.json().get("data") or {}
        points = []
        for row in data.get("trends") or []:
            fields = str(row).split(",")
            if len(fields) < 8:
                continue
            try:
                points.append({"time": fields[0][-5:], "price": float(fields[1]), "average_price": float(fields[7]), "volume": float(fields[5]), "amount": float(fields[6])})
            except ValueError:
                continue
        if len(points) < 2:
            raise RuntimeError("东方财富未返回完整分时数据")
        return points, "eastmoney", str((data.get("trends") or [""])[0])[:10]

    async def _fetch_intraday_tencent(self, code: str) -> tuple[list[dict[str, Any]], str, str]:
        symbol = ("sh" if code.startswith("6") else "sz") + code
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query", params={"code": symbol})
            response.raise_for_status()
        quote = (response.json().get("data") or {}).get(symbol) or {}
        rows = ((quote.get("data") or {}).get("data") or [])
        points, previous_volume = [], 0.0
        for row in rows:
            fields = str(row).split()
            if len(fields) < 3:
                continue
            try:
                total = float(fields[2]); points.append({"time": f"{fields[0][:2]}:{fields[0][2:]}", "price": float(fields[1]), "average_price": None, "volume": max(0, total - previous_volume), "amount": 0}); previous_volume = total
            except ValueError:
                continue
        if len(points) < 2:
            raise RuntimeError("腾讯财经未返回完整分时数据")
        return points, "tencent", str((quote.get("data") or {}).get("date") or "")

    async def _tushare_query(self, api_name: str, fields: str, params: dict[str, Any]) -> dict[str, Any]:
        token = market_chart_service._tushare_token()
        if not token:
            raise RuntimeError("尚未配置 Tushare Pro Token")
        body = {"api_name": api_name, "token": token, "params": params, "fields": fields}
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://api.tushare.pro", json=body)
            response.raise_for_status()
        payload = response.json()
        if payload.get("code", 0) != 0:
            raise RuntimeError(str(payload.get("msg") or f"Tushare {api_name} 请求失败"))
        return payload

    @staticmethod
    def _tushare_first(payload: dict[str, Any]) -> dict[str, Any]:
        data = payload.get("data") or {}
        fields = data.get("fields") or []
        rows = data.get("items") or []
        return dict(zip(fields, rows[0])) if rows else {}

    @staticmethod
    def _tushare_unavailable_reason(module: str) -> str:
        labels = {
            "fundamentals": "财务指标暂未返回可核验字段。",
            "valuation": "估值指标暂未返回可核验字段。",
            "capital_flow": "资金数据暂未返回可核验字段。",
        }
        return labels.get(module, "该数据模块暂未返回可核验字段。")

    async def _fetch_fundamentals(self, code: str) -> dict[str, Any]:
        fields = "ts_code,ann_date,end_date,revenue_yoy,netprofit_yoy,grossprofit_margin,roe,debt_to_assets,ocf_yoy"
        try:
            item = self._tushare_first(await self._tushare_query("fina_indicator", fields, {"ts_code": self._ts_code(code), "limit": 1}))
            if not item:
                return self._unavailable("Tushare 未返回最新财务指标。")
            return {"available": True, "provider": "tushare", "data_as_of": item.get("end_date") or item.get("ann_date"), "revenue_yoy": item.get("revenue_yoy"), "profit_yoy": item.get("netprofit_yoy"), "gross_margin": item.get("grossprofit_margin"), "roe": item.get("roe"), "debt_to_assets": item.get("debt_to_assets"), "operating_cashflow_yoy": item.get("ocf_yoy")}
        except Exception:
            return self._unavailable(self._tushare_unavailable_reason("fundamentals"))

    async def _fetch_valuation(self, code: str) -> dict[str, Any]:
        fields = "ts_code,trade_date,pe_ttm,pb,ps_ttm,dv_ttm,turnover_rate,volume_ratio,total_mv,circ_mv"
        try:
            item = self._tushare_first(await self._tushare_query("daily_basic", fields, {"ts_code": self._ts_code(code), "limit": 1}))
            if not item:
                return self._unavailable("Tushare 未返回估值指标。")
            return {"available": True, "provider": "tushare", "data_as_of": item.get("trade_date"), "pe_ttm": item.get("pe_ttm"), "pb": item.get("pb"), "ps_ttm": item.get("ps_ttm"), "dividend_yield": item.get("dv_ttm"), "turnover_rate": item.get("turnover_rate"), "volume_ratio": item.get("volume_ratio"), "total_mv": item.get("total_mv"), "circ_mv": item.get("circ_mv")}
        except Exception:
            return self._unavailable(self._tushare_unavailable_reason("valuation"))

    async def _fetch_capital_flow(self, code: str) -> dict[str, Any]:
        fields = "ts_code,trade_date,buy_lg_amount,sell_lg_amount,net_mf_amount"
        try:
            item = self._tushare_first(await self._tushare_query("moneyflow", fields, {"ts_code": self._ts_code(code), "limit": 1}))
            if not item:
                return self._unavailable("Tushare 未返回资金流数据。")
            return {"available": True, "provider": "tushare", "data_as_of": item.get("trade_date"), "large_buy_amount": item.get("buy_lg_amount"), "large_sell_amount": item.get("sell_lg_amount"), "main_net_inflow": item.get("net_mf_amount")}
        except Exception:
            return self._unavailable(self._tushare_unavailable_reason("capital_flow"))

    async def _fetch_company_profile(self, code: str) -> dict[str, Any]:
        cached = self._company_profile_cache.get(code)
        if cached and time.monotonic() - cached[0] < 24 * 3600:
            return {**cached[1], "cached": True}
        if time.monotonic() < self._tushare_profile_cooldown_until:
            return self._unavailable("公司概况将由智能体 MCP 或公开来源补齐。")
        token = market_chart_service._tushare_token()
        if not token:
            return {"available": False, "reason": "尚未配置 Tushare Pro Token。"}
        body = {"api_name": "stock_basic", "token": token, "params": {"ts_code": self._ts_code(code), "exchange": ""}, "fields": "ts_code,name,industry,market,exchange,chairman,major_business,main_business"}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post("https://api.tushare.pro", json=body)
                response.raise_for_status()
            data = response.json()
        except httpx.HTTPError:
            self._tushare_profile_cooldown_until = time.monotonic() + 15 * 60
            return self._unavailable("公司概况将由智能体 MCP 或公开来源补齐。")
        rows = (data.get("data") or {}).get("items") or []
        fields = (data.get("data") or {}).get("fields") or []
        if not rows:
            message = str(data.get("msg") or "")
            if any(token in message.lower() for token in ("频率", "频次", "权限", "limit", "permission")):
                self._tushare_profile_cooldown_until = time.monotonic() + 3600
                return self._unavailable("公司概况将由智能体 MCP 或公开来源补齐。")
            return {"available": False, "reason": "公司概况暂未返回可核验字段。"}
        item = dict(zip(fields, rows[0]))
        profile = {
            "available": True,
            "provider": "tushare",
            "data_as_of": datetime.now().date().isoformat(),
            "code": item.get("ts_code"),
            "name": item.get("name"),
            "industry": item.get("industry"),
            "market": item.get("market"),
            "exchange": item.get("exchange"),
            "chairman": item.get("chairman"),
            "major_business": item.get("major_business") or item.get("main_business"),
        }
        self._company_profile_cache[code] = (time.monotonic(), profile)
        return profile

    def _build_payload(self, code: str, name: str, provider: str, candles: list[dict[str, Any]], company_profile: dict[str, Any] | None = None, fundamentals: dict[str, Any] | None = None, valuation: dict[str, Any] | None = None, capital_flow: dict[str, Any] | None = None) -> dict[str, Any]:
        closes = [item["close"] for item in candles]
        latest = candles[-1]
        ma = {str(period): round(sum(closes[-period:]) / period, 3) for period in (5, 10, 20)}
        macd = self._macd(closes)
        rsi = {"rsi6": self._rsi(closes, 6), "rsi12": self._rsi(closes, 12)}
        kdj = self._kdj(candles)
        boll = self._boll(closes, 20)
        recent = candles[-20:]
        support = round(min(item["low"] for item in recent), 3)
        resistance = round(max(item["high"] for item in recent), 3)
        avg_volume_5 = sum(item["volume"] for item in candles[-5:]) / 5
        volume_ratio = latest["volume"] / avg_volume_5 if avg_volume_5 else None
        trend = "均线多头排列" if ma["5"] > ma["10"] > ma["20"] else ("均线空头排列" if ma["5"] < ma["10"] < ma["20"] else "均线交错")
        fundamentals = fundamentals or self._unavailable("财务指标待接入。")
        valuation = valuation or self._unavailable("估值指标待接入。")
        capital_flow = capital_flow or self._unavailable("资金数据待接入。")
        technical_score = 70 if ma["5"] > ma["10"] > ma["20"] else (35 if ma["5"] < ma["10"] < ma["20"] else 50)
        dimensions = [{"key": "technical", "label": "技术面", "score": technical_score}]
        if fundamentals.get("available"):
            dimensions.append({"key": "fundamentals", "label": "基本面", "score": 60})
        if valuation.get("available"):
            dimensions.append({"key": "valuation", "label": "估值", "score": 55})
        if capital_flow.get("available"):
            dimensions.append({"key": "capital_flow", "label": "资金面", "score": 55})
        coverage = round((2 + int(fundamentals.get("available", False)) + int(valuation.get("available", False)) + int(capital_flow.get("available", False))) / 5 * 100)
        scores = {"available": len(dimensions) >= 3, "score": round(sum(item["score"] for item in dimensions) / len(dimensions)), "coverage_percent": coverage, "reason": "至少三项真实数据维度可用后展示研究健康度。", "as_of": latest["date"], "dimensions": dimensions}
        return {
            "market_snapshot": {"available": True, "open": latest["open"], "high": latest["high"], "low": latest["low"], "close": latest["close"], "last_price": latest["close"], "change_percent": latest["change_percent"], "turnover_amount": latest["amount"], "turnover_rate": None, "amplitude_percent": round((latest["high"] - latest["low"]) / latest["close"] * 100, 3) if latest["close"] else None, "data_as_of": latest["date"], "provider": provider},
            "technical": {"available": True, "candles": candles[-90:], "ma": ma, "macd": macd, "rsi": rsi, "kdj": kdj, "boll": boll, "support": support, "resistance": resistance, "volume_ratio_5": round(volume_ratio, 2) if volume_ratio else None, "interpretation": f"{trend}；最新成交量相对 5 日均量{'放大' if volume_ratio and volume_ratio >= 1 else '偏弱或接近均量'}。", "data_as_of": latest["date"], "provider": provider},
            "company_profile": company_profile or {"available": False, "reason": "公司概况数据暂未接入授权源。"},
            "fundamentals": {**fundamentals, "valuation": valuation},
            "capital_flow": capital_flow,
            "institutional_view": self._unavailable("机构评级、一致预期和目标价需要授权数据源，当前未接入。"),
            "event_timeline": [],
            "scores": scores,
            "data_modules": {"market": "available", "technical": "available", "fundamentals": "available" if fundamentals.get("available") else "unavailable", "capital_flow": "available" if capital_flow.get("available") else "unavailable", "institutional": "unavailable", "events": "agent"},
        }

    @staticmethod
    def _unavailable(reason: str) -> dict[str, Any]:
        return {"available": False, "reason": reason}

    @staticmethod
    def _boll(values: list[float], period: int) -> dict[str, float | None]:
        if len(values) < period:
            return {"mid": None, "upper": None, "lower": None}
        window = values[-period:]
        mid = sum(window) / period
        deviation = math.sqrt(sum((value - mid) ** 2 for value in window) / period)
        return {"mid": round(mid, 3), "upper": round(mid + 2 * deviation, 3), "lower": round(mid - 2 * deviation, 3)}

    @staticmethod
    def _kdj(candles: list[dict[str, Any]], period: int = 9) -> dict[str, float | None]:
        if len(candles) < period:
            return {"k": None, "d": None, "j": None}
        k, d = 50.0, 50.0
        for index in range(period - 1, len(candles)):
            window = candles[index - period + 1:index + 1]
            high = max(item["high"] for item in window)
            low = min(item["low"] for item in window)
            close = candles[index]["close"]
            rsv = 50.0 if high == low else (close - low) / (high - low) * 100
            k = 2 / 3 * k + 1 / 3 * rsv
            d = 2 / 3 * d + 1 / 3 * k
        return {"k": round(k, 3), "d": round(d, 3), "j": round(3 * k - 2 * d, 3)}

    def _empty(self, code: str, name: str, reason: str) -> dict[str, Any]:
        unavailable = self._unavailable(reason)
        return {"market_snapshot": unavailable, "technical": unavailable, "fundamentals": self._unavailable("财务指标待接入。"), "capital_flow": self._unavailable("资金数据待接入。"), "institutional_view": self._unavailable("机构评级数据待接入。"), "event_timeline": [], "scores": {"available": False, "coverage_percent": 0, "reason": reason, "dimensions": []}, "data_modules": {"market": "unavailable", "technical": "unavailable", "fundamentals": "unavailable", "capital_flow": "unavailable", "institutional": "unavailable", "events": "agent"}}

    @staticmethod
    def _ema(values: list[float], period: int) -> list[float]:
        alpha = 2 / (period + 1)
        result = [values[0]]
        for value in values[1:]:
            result.append(value * alpha + result[-1] * (1 - alpha))
        return result

    def _macd(self, values: list[float]) -> dict[str, float]:
        fast, slow = self._ema(values, 12), self._ema(values, 26)
        dif = [a - b for a, b in zip(fast, slow)]
        dea = self._ema(dif, 9)
        return {"dif": round(dif[-1], 3), "dea": round(dea[-1], 3), "histogram": round((dif[-1] - dea[-1]) * 2, 3)}

    @staticmethod
    def _rsi(values: list[float], period: int) -> float | None:
        if len(values) <= period:
            return None
        changes = [values[index] - values[index - 1] for index in range(1, len(values))][-period:]
        gains = sum(max(value, 0) for value in changes) / period
        losses = sum(max(-value, 0) for value in changes) / period
        if not losses:
            return 100.0 if gains else 50.0
        return round(100 - 100 / (1 + gains / losses), 2)


stock_data_service = StockDataService()
