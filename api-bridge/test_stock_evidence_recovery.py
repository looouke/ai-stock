import json
import unittest

import server


class StockEvidenceRecoveryTests(unittest.TestCase):
    def tool_block(self, tool_name, data, field_desc=""):
        inner = json.dumps({"code": 0, "data": data, "fieldDesc": field_desc}, ensure_ascii=False)
        outer = json.dumps({"result": inner}, ensure_ascii=False)
        return f'<untrusted_tool_result source="{tool_name}">\n{outer}\n</untrusted_tool_result>'

    def test_recovers_quote_financials_and_events_from_nested_mcp_results(self):
        raw = "<hermes_tool_evidence>\n" + "\n".join([
            self.tool_block("mcp__investoday__get_stock_quote_realtime", {
                "stockCode": "600519", "stockName": "贵州茅台", "currentPrice": 1500.5,
                "changeRatio": 0.0123, "dealMoney": 1230000000, "dataTime": "2026-08-25 15:00:00",
            }),
            self.tool_block(
                "mcp__investoday__get_stock_finance_profit_ability",
                {"f2030": "91.2", "f2060": "29.5"},
                "- **f2030**: 毛利率%(TTM) (type: string)\n- **f2060**: 股本回报率ROE%(TTM) (type: string)",
            ),
            self.tool_block(
                "mcp__investoday__get_stock_finance_valuation",
                {"f2250": "20.1", "f2260": "18.5", "f2290": "6.4"},
                "- **f2250**: 市盈率当前值(TTM) (type: string)\n- **f2260**: 预估市盈率当前值(TTM) (type: string)\n- **f2290**: 市净率当前值(TTM) (type: string)",
            ),
            self.tool_block("mcp__investoday__list_announcements", {
                "records": [{"announcementTitle": "贵州茅台年度报告", "publishDate": "2026-03-31", "url": "https://example.com/600519.pdf"}]
            }),
            self.tool_block("mcp__investoday__list_entity_related_news", {
                "records": [
                    {"newsTitle": "其他公司股价上涨", "summary": "与目标公司无关"},
                    {"newsTitle": "茅台集团优化渠道", "summary": "贵州茅台相关渠道动态"},
                ]
            }),
        ])
        result = server.recover_stock_data_from_tool_evidence(raw, "investoday", "600519", "贵州茅台")
        self.assertTrue(result["available"])
        self.assertEqual(result["market_snapshot"]["last_price"], 1500.5)
        self.assertEqual(result["market_snapshot"]["change_percent"], 1.23)
        self.assertTrue(result["fundamentals"]["available"])
        self.assertEqual(result["fundamentals"]["profitability"]["gross_margin_pct"], "91.2")
        self.assertEqual(result["fundamentals"]["profitability"]["roe_pct"], "29.5")
        self.assertEqual(result["valuation"]["pe_ttm"], "20.1")
        self.assertEqual(result["valuation"]["pe_forward"], "18.5")
        self.assertEqual(result["valuation"]["pb"], "6.4")
        self.assertEqual(result["event_timeline"][0]["title"], "贵州茅台年度报告")
        self.assertEqual(result["event_timeline"][1]["title"], "茅台集团优化渠道")
        self.assertEqual(result["sources"][0]["url"], "https://example.com/600519.pdf")

    def test_dashboard_evidence_excludes_tool_descriptions_and_skill_documents(self):
        actual = self.tool_block(
            "mcp__investoday__get_stock_quote_realtime",
            {"stockCode": "688361", "currentPrice": 338.99},
        )
        messages = [
            {"role": "tool", "name": "tool_describe", "content": "返回数据结构 retrieved_entities entity_code"},
            {"role": "tool", "name": "skill_view", "content": "SKILL.md usage"},
            {"role": "tool", "name": "tool_search", "content": "tdx_lookup_stock JSON Schema"},
            {"role": "tool", "name": "mcp__investoday__get_stock_quote_realtime", "content": actual},
        ]
        recovered = server.recoverable_hermes_tool_contents(messages)
        self.assertEqual(recovered, [actual])

    def test_report_text_recovery_rejects_tool_manual(self):
        raw = """## 返回数据结构
证券类返回 retrieved_entities 数组，每项包含 entity_code、entity_name、entity_type。
期货使用 range=\"QH\"，以 /v1/rag-entity-retrieve 结果为准。
"""
        self.assertEqual(server.recover_stock_report_text(raw, "中科飞测", "688361"), {})


if __name__ == "__main__":
    unittest.main()
