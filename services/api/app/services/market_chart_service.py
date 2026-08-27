from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx


class MarketChartService:
    """Fetch and normalize index OHLCV data behind a provider boundary."""

    MARKETS = {
        "sh": {"label": "沪市", "name": "上证指数", "eastmoney_secid": "1.000001", "tushare_code": "000001.SH"},
        "sz": {"label": "深市", "name": "深证成指", "eastmoney_secid": "0.399001", "tushare_code": "399001.SZ"},
        "cyb": {"label": "创业板", "name": "创业板指", "eastmoney_secid": "0.399006", "tushare_code": "399006.SZ"},
    }
    PROVIDERS = {"eastmoney", "tushare"}

    def __init__(self) -> None:
        self._settings_path = Path(__file__).resolve().parents[2] / "data" / "market_chart_settings.json"
        self._secrets_path = Path(__file__).resolve().parents[2] / "data" / "market_chart_secrets.json"
        self._intraday_store_path = Path(__file__).resolve().parents[2] / "data" / "market_intraday_cache.json"
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _tushare_token(self) -> str:
        try:
            secrets = json.loads(self._secrets_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            secrets = {}
        return str(secrets.get("tushare_token") or os.getenv("TUSHARE_TOKEN", "")).strip()

    def get_settings(self) -> dict[str, Any]:
        default = {"provider": "eastmoney", "stock_research_provider": "tushare", "mcp_source": "investoday", "cache_seconds": 300, "intraday_cache_seconds": 60, "stock_public_fallback_enabled": True, "stock_a_data_fallback_enabled": True, "stock_agent_mcp_precollect_enabled": False}
        try:
            saved = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        provider = str(saved.get("provider") or default["provider"]).lower()
        stock_research_provider = str(saved.get("stock_research_provider") or default["stock_research_provider"]).lower()
        mcp_source = str(saved.get("mcp_source") or default["mcp_source"]).lower()
        cache_seconds = int(saved.get("cache_seconds") or default["cache_seconds"])
        intraday_cache_seconds = int(saved.get("intraday_cache_seconds") or default["intraday_cache_seconds"])
        tushare_configured = bool(self._tushare_token())
        stock_fallback = bool(saved.get("stock_public_fallback_enabled", True))
        a_data_fallback = bool(saved.get("stock_a_data_fallback_enabled", True))
        return {
            "provider": provider if provider in self.PROVIDERS else default["provider"],
            "stock_research_provider": stock_research_provider if stock_research_provider in {"public", "tushare", "agent_mcp"} else default["stock_research_provider"],
            "mcp_source": mcp_source if mcp_source in {"mymcp", "investoday", "tdx-finance", "mx-ds-mcp"} else default["mcp_source"],
            "cache_seconds": max(30, min(cache_seconds, 3600)),
            "intraday_cache_seconds": max(15, min(intraday_cache_seconds, 600)),
            "tushare_configured": tushare_configured,
            "stock_public_fallback_enabled": stock_fallback,
            "stock_a_data_fallback_enabled": a_data_fallback,
            "stock_agent_mcp_precollect_enabled": bool(saved.get("stock_agent_mcp_precollect_enabled", False)),
            "stock_data_modules": {
                "行情与技术": "已配置" if provider == "eastmoney" or tushare_configured or stock_fallback else "未配置",
                "基本面与估值": "待接入",
                "资金与筹码": "待接入",
                "机构评级": "待接入",
                "事件日历": "由智能体整理",
            },
        }

    def update_settings(
        self,
        provider: str,
        cache_seconds: int,
        intraday_cache_seconds: int = 60,
        tushare_token: str | None = None,
        stock_public_fallback_enabled: bool = True,
        stock_research_provider: str = "tushare",
        mcp_source: str = "investoday",
        stock_a_data_fallback_enabled: bool = True,
    ) -> dict[str, Any]:
        provider = provider.lower().strip()
        if provider not in self.PROVIDERS:
            raise ValueError("Unsupported market chart provider")
        if stock_research_provider not in {"public", "tushare", "agent_mcp"}:
            raise ValueError("Unsupported stock research provider")
        if mcp_source not in {"mymcp", "investoday", "tdx-finance", "mx-ds-mcp"}:
            raise ValueError("Unsupported MCP source")
        payload = {
            "provider": provider,
            "stock_research_provider": stock_research_provider,
            "mcp_source": mcp_source,
            "cache_seconds": max(30, min(int(cache_seconds), 3600)),
            "intraday_cache_seconds": max(15, min(int(intraday_cache_seconds), 600)),
            "stock_public_fallback_enabled": bool(stock_public_fallback_enabled),
            "stock_a_data_fallback_enabled": bool(stock_a_data_fallback_enabled),
        }
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        self._settings_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if tushare_token and tushare_token.strip():
            self._secrets_path.write_text(
                json.dumps({"tushare_token": tushare_token.strip()}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        self._cache.clear()
        return self.get_settings()

    async def get_chart(self, market: str, limit: int = 60, period: str = "day") -> dict[str, Any]:
        if market not in self.MARKETS:
            raise ValueError("Unsupported market")
        if period not in {"day", "intraday"}:
            raise ValueError("Unsupported chart period")
        limit = max(30, min(limit, 240))
        settings = self.get_settings()
        cache_key = f"{settings['provider']}:{period}:{market}:{limit}"
        cached = self._cache.get(cache_key)
        ttl = settings["intraday_cache_seconds"] if period == "intraday" else settings["cache_seconds"]
        if cached and time.monotonic() - cached[0] < ttl:
            return {**cached[1], "cached": True}

        if period == "intraday":
            try:
                result = await self._fetch_intraday(market)
                self._save_last_intraday(market, result)
            except (httpx.HTTPError, ValueError, RuntimeError):
                result = self._load_last_intraday(market)
                if not result:
                    raise
        elif settings["provider"] == "tushare":
            result = await self._fetch_tushare(market, limit)
        else:
            result = await self._fetch_eastmoney(market, limit)
        self._cache[cache_key] = (time.monotonic(), result)
        return {**result, "cached": False}

    async def _fetch_intraday(self, market: str) -> dict[str, Any]:
        if self.get_settings()["provider"] == "tushare":
            return await self._fetch_tushare_intraday(market)
        try:
            return await self._fetch_eastmoney_intraday(market)
        except (httpx.HTTPError, ValueError, RuntimeError):
            return await self._fetch_tencent_intraday(market)

    async def _fetch_eastmoney_intraday(self, market: str) -> dict[str, Any]:
        params = {
            "secid": self.MARKETS[market]["eastmoney_secid"], "ndays": "1", "iscr": "0", "iscca": "0",
            "fields1": "f1,f2,f3,f4,f5,f6,f7,f8", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        }
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://push2his.eastmoney.com/api/qt/stock/trends2/get", params=params)
            response.raise_for_status()
        data = response.json().get("data") or {}
        points = []
        for line in data.get("trends") or []:
            fields = str(line).split(",")
            if len(fields) < 8:
                continue
            try:
                points.append({
                    "time": fields[0][-5:], "price": float(fields[1]), "average_price": float(fields[7]),
                    "volume": float(fields[5]), "amount": float(fields[6]),
                })
            except ValueError:
                continue
        if len(points) < 2:
            raise RuntimeError("Eastmoney intraday data is not complete")
        return self._intraday_response(market, "eastmoney", points, float(data.get("preClose") or 0), str((data.get("trends") or [""])[0])[:10])

    async def _fetch_tencent_intraday(self, market: str) -> dict[str, Any]:
        symbol = {"sh": "sh000001", "sz": "sz399001", "cyb": "sz399006"}[market]
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://web.ifzq.gtimg.cn/appstock/app/minute/query", params={"code": symbol})
            response.raise_for_status()
        quote = (response.json().get("data") or {}).get(symbol) or {}
        raw = ((quote.get("data") or {}).get("data") or [])
        points = []
        previous_total = 0.0
        for line in raw:
            fields = str(line).split()
            if len(fields) < 3:
                continue
            try:
                cumulative_volume = float(fields[2])
                points.append({
                    "time": f"{fields[0][:2]}:{fields[0][2:]}", "price": float(fields[1]),
                    "average_price": None, "volume": max(0, cumulative_volume - previous_total),
                    "amount": 0,
                })
                previous_total = cumulative_volume
            except ValueError:
                continue
        previous_close = float(((quote.get("qt") or {}).get(symbol) or [0, 0, 0, 0, 0])[4] or 0)
        if len(points) < 2:
            raise RuntimeError("Tencent intraday data is not complete")
        return self._intraday_response(market, "tencent", points, previous_close, str((quote.get("data") or {}).get("date") or ""))

    async def _fetch_tushare_intraday(self, market: str) -> dict[str, Any]:
        token = self._tushare_token()
        if not token:
            raise RuntimeError("Tushare Pro token is not configured on the server")
        body = {
            "api_name": "index_min", "token": token,
            "params": {"ts_code": self.MARKETS[market]["tushare_code"], "freq": "1min"},
            "fields": "trade_time,close,vol,amount",
        }
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://api.tushare.pro", json=body)
            response.raise_for_status()
        payload = response.json()
        if payload.get("code", 0) != 0:
            raise RuntimeError(str(payload.get("msg") or "Tushare intraday request failed"))
        fields = payload.get("data", {}).get("fields", [])
        rows = list(reversed(payload.get("data", {}).get("items", [])))
        points = []
        for row in rows:
            item = dict(zip(fields, row))
            try:
                points.append({
                    "time": str(item["trade_time"])[-8:-3], "price": float(item["close"]),
                    "average_price": None, "volume": float(item.get("vol") or 0), "amount": float(item.get("amount") or 0),
                })
            except (KeyError, TypeError, ValueError):
                continue
        data_date = str(points[-1]["time"] if points else "")[:10]
        return self._intraday_response(market, "tushare", points, 0, data_date)

    async def _fetch_eastmoney(self, market: str, limit: int) -> dict[str, Any]:
        meta = self.MARKETS[market]
        params = {
            "secid": meta["eastmoney_secid"], "klt": "101", "fqt": "1", "lmt": str(limit), "end": "20500101",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        }
        try:
            async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
                response = await client.get("https://push2his.eastmoney.com/api/qt/stock/kline/get", params=params)
                response.raise_for_status()
            data = response.json().get("data") or {}
        except (httpx.HTTPError, ValueError):
            return await self._fetch_tencent(market, limit)
        candles = []
        for line in data.get("klines") or []:
            fields = str(line).split(",")
            if len(fields) < 6:
                continue
            try:
                candles.append({
                    "date": fields[0], "open": float(fields[1]), "close": float(fields[2]),
                    "high": float(fields[3]), "low": float(fields[4]), "volume": float(fields[5]),
                    "amount": float(fields[6]) if len(fields) > 6 else 0,
                    "change_percent": float(fields[8]) if len(fields) > 8 else 0,
                })
            except ValueError:
                continue
        if not candles:
            return await self._fetch_tencent(market, limit)
        return self._response(market, "eastmoney", candles)

    async def _fetch_tencent(self, market: str, limit: int) -> dict[str, Any]:
        symbol = {"sh": "sh000001", "sz": "sz399001", "cyb": "sz399006"}[market]
        params = {"param": f"{symbol},day,,,{limit},qfq"}
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "Mozilla/5.0"}) as client:
            response = await client.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get", params=params)
            response.raise_for_status()
        data = response.json().get("data") or {}
        market_data = data.get(symbol) or {}
        rows = market_data.get("qfqday") or market_data.get("day") or []
        candles = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            try:
                candles.append({
                    "date": str(row[0]), "open": float(row[1]), "close": float(row[2]),
                    "high": float(row[3]), "low": float(row[4]), "volume": float(row[5]),
                    "amount": 0, "change_percent": 0,
                })
            except (TypeError, ValueError):
                continue
        if len(candles) > 1:
            previous_close = candles[-2]["close"]
            candles[-1]["change_percent"] = ((candles[-1]["close"] - previous_close) / previous_close * 100) if previous_close else 0
        return self._response(market, "tencent", candles)

    async def _fetch_tushare(self, market: str, limit: int) -> dict[str, Any]:
        token = self._tushare_token()
        if not token:
            raise RuntimeError("Tushare Pro token is not configured on the server")
        body = {
            "api_name": "index_daily",
            "token": token,
            "params": {"ts_code": self.MARKETS[market]["tushare_code"]},
            "fields": "ts_code,trade_date,open,high,low,close,pre_close,vol,amount,pct_chg",
        }
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://api.tushare.pro", json=body)
            response.raise_for_status()
        payload = response.json()
        if payload.get("code", 0) != 0:
            raise RuntimeError(str(payload.get("msg") or "Tushare request failed"))
        fields = payload.get("data", {}).get("fields", [])
        rows = payload.get("data", {}).get("items", [])
        candles = []
        for row in rows[:limit]:
            item = dict(zip(fields, row))
            try:
                date = str(item["trade_date"])
                candles.append({
                    "date": f"{date[:4]}-{date[4:6]}-{date[6:8]}", "open": float(item["open"]),
                    "close": float(item["close"]), "high": float(item["high"]), "low": float(item["low"]),
                    "volume": float(item.get("vol") or 0), "amount": float(item.get("amount") or 0),
                    "change_percent": float(item.get("pct_chg") or 0),
                })
            except (KeyError, TypeError, ValueError):
                continue
        candles.reverse()
        return self._response(market, "tushare", candles)

    def _response(self, market: str, provider: str, candles: list[dict[str, Any]]) -> dict[str, Any]:
        if not candles:
            raise RuntimeError("No market candle data returned")
        latest = candles[-1]
        return {
            "market": market,
            "market_label": self.MARKETS[market]["label"],
            "index_name": self.MARKETS[market]["name"],
            "provider": provider,
            "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "data_as_of": latest["date"],
            "latest": latest,
            "candles": candles,
        }

    def _intraday_response(self, market: str, provider: str, points: list[dict[str, Any]], previous_close: float, data_as_of: str = "") -> dict[str, Any]:
        if not points:
            raise RuntimeError("No intraday market data returned")
        latest = points[-1]
        data_date = data_as_of.strip()
        if len(data_date) == 8 and data_date.isdigit():
            data_date = f"{data_date[:4]}-{data_date[4:6]}-{data_date[6:8]}"
        if not data_date or len(data_date) < 10:
            data_date = datetime.now().astimezone().date().isoformat()
        return {
            "market": market,
            "market_label": self.MARKETS[market]["label"],
            "index_name": self.MARKETS[market]["name"],
            "period": "intraday",
            "provider": provider,
            "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "data_as_of": data_date,
            "previous_close": previous_close,
            "latest": latest,
            "points": points,
        }

    def _save_last_intraday(self, market: str, result: dict[str, Any]) -> None:
        try:
            saved = json.loads(self._intraday_store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        saved[market] = result
        self._intraday_store_path.parent.mkdir(parents=True, exist_ok=True)
        self._intraday_store_path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    def _load_last_intraday(self, market: str) -> dict[str, Any] | None:
        try:
            saved = json.loads(self._intraday_store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        item = saved.get(market)
        if not isinstance(item, dict) or len(item.get("points") or []) < 2:
            return None
        return {**item, "stale": True}


market_chart_service = MarketChartService()
