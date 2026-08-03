from __future__ import annotations

import math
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

    @staticmethod
    def _ts_code(code: str) -> str:
        return f"{code}.SH" if code.startswith("6") else f"{code}.SZ"

    @staticmethod
    def _eastmoney_secid(code: str) -> str:
        return f"1.{code}" if code.startswith("6") else f"0.{code}"

    async def get_research_data(self, stock_code: str, stock_name: str = "") -> dict[str, Any]:
        code = str(stock_code).strip().upper()
        cache_key = f"{market_chart_service.get_settings()['provider']}:{code}"
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < market_chart_service.get_settings()["cache_seconds"]:
            return {**cached[1], "cached": True}
        if not code.isdigit() or len(code) != 6:
            return self._empty(code, stock_name, "仅支持 6 位 A 股代码获取结构化行情数据。")
        try:
            settings = market_chart_service.get_settings()
            if settings["provider"] == "tushare":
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
        self._cache[cache_key] = (time.monotonic(), payload)
        return {**payload, "cached": False}

    async def get_chart(self, stock_code: str, period: str = "day") -> dict[str, Any]:
        if period == "day":
            data = await self.get_research_data(stock_code)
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

    def _build_payload(self, code: str, name: str, provider: str, candles: list[dict[str, Any]]) -> dict[str, Any]:
        closes = [item["close"] for item in candles]
        latest = candles[-1]
        ma = {str(period): round(sum(closes[-period:]) / period, 3) for period in (5, 10, 20)}
        macd = self._macd(closes)
        rsi = {"rsi6": self._rsi(closes, 6), "rsi12": self._rsi(closes, 12)}
        avg_volume_5 = sum(item["volume"] for item in candles[-5:]) / 5
        volume_ratio = latest["volume"] / avg_volume_5 if avg_volume_5 else None
        trend = "均线多头排列" if ma["5"] > ma["10"] > ma["20"] else ("均线空头排列" if ma["5"] < ma["10"] < ma["20"] else "均线交错")
        return {
            "market_snapshot": {"available": True, "last_price": latest["close"], "change_percent": latest["change_percent"], "turnover_amount": latest["amount"], "turnover_rate": None, "data_as_of": latest["date"], "provider": provider},
            "technical": {"available": True, "candles": candles[-90:], "ma": ma, "macd": macd, "rsi": rsi, "volume_ratio_5": round(volume_ratio, 2) if volume_ratio else None, "interpretation": f"{trend}；最新成交量相对 5 日均量{'放大' if volume_ratio and volume_ratio >= 1 else '偏弱或接近均量'}。", "data_as_of": latest["date"], "provider": provider},
            "fundamentals": self._unavailable("财务指标待配置 Tushare 财务接口后展示。"),
            "capital_flow": self._unavailable("主力资金、两融和持仓数据待接入授权数据源。"),
            "institutional_view": self._unavailable("机构评级、一致预期和目标价需要授权数据源，当前未接入。"),
            "event_timeline": [],
            "scores": {"available": False, "coverage_percent": 33, "reason": "目前仅有经验证的行情与技术数据；财务、资金和机构预期未接入，暂不生成综合评分。", "as_of": latest["date"], "dimensions": []},
            "data_modules": {"market": "available", "technical": "available", "fundamentals": "unavailable", "capital_flow": "unavailable", "institutional": "unavailable", "events": "agent"},
        }

    @staticmethod
    def _unavailable(reason: str) -> dict[str, Any]:
        return {"available": False, "reason": reason}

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
