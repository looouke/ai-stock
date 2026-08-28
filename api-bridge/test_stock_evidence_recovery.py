import json
import unittest

import server


class StockEvidenceRecoveryTests(unittest.TestCase):
    def tool_block(self, tool_name, data, field_desc=""):
        inner = json.dumps({"code": 0, "data": data, "fieldDesc": field_desc}, ensure_ascii=False)
        outer = json.dumps({"result": inner}, ensure_ascii=False)
        return f'<untrusted_tool_result source="{tool_name}">\n{outer}\n</untrusted_tool_result>'

    def structured_tool_block(self, tool_name, entry, tables):
        outer = {
            "result": "TDX request succeeded",
            "structuredContent": {
                "ok": True,
                "entry": entry,
                "response": {"transformed": {"summary": "structured facts", "tables": tables}},
            },
        }
        return f'<untrusted_tool_result source="{tool_name}">\n{json.dumps(outer, ensure_ascii=False)}\n</untrusted_tool_result>'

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
            self.tool_block("mcp__investoday__get_stock_f10", {
                "stockName": "贵州茅台", "industryName": "白酒", "companyIntro": "公司从事茅台酒及系列酒生产销售。",
                "mainBusiness": "茅台酒、系列酒及相关产品", "chairman": "张德芹",
            }),
            self.tool_block("mcp__investoday__list_announcements", {
                "records": [{"announcementTitle": "贵州茅台年度报告", "publishDate": "2026-03-31", "url": "https://example.com/600519.pdf"}]
            }),
            self.tool_block("mcp__investoday__list_entity_related_news", {
                "records": [
                    {"newsTitle": "其他公司股价上涨", "summary": "与目标公司无关"},
                    {"newsTitle": "茅台集团优化渠道", "summary": "贵州茅台相关渠道动态"},
                    {"articleTitle": "白酒行业渠道库存仍待观察", "description": "行业需求与渠道去化节奏会影响白酒企业经营预期", "sourceLink": "https://example.com/liquor-news"},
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
        self.assertEqual(result["company_profile"]["公司介绍"], "公司从事茅台酒及系列酒生产销售。")
        self.assertEqual(result["company_profile"]["主营业务"], "茅台酒、系列酒及相关产品")
        self.assertEqual(result["event_timeline"][0]["title"], "贵州茅台年度报告")
        self.assertEqual(result["event_timeline"][1]["title"], "茅台集团优化渠道")
        self.assertEqual(result["event_timeline"][2]["title"], "白酒行业渠道库存仍待观察")
        self.assertEqual(result["event_timeline"][2]["source_url"], "https://example.com/liquor-news")
        self.assertEqual(result["sources"][0]["url"], "https://example.com/600519.pdf")

    def test_merges_recovered_evidence_into_partial_agent_report(self):
        raw = "<hermes_tool_evidence>\n" + self.tool_block("mcp__investoday__get_stock_f10", {
            "stockName": "贵州茅台", "industryName": "白酒", "mainBusiness": "茅台酒、系列酒及相关产品",
        }) + self.tool_block("mcp__investoday__list_entity_related_news", {
            "records": [{"newsTitle": "白酒行业渠道库存仍待观察", "summary": "行业需求与渠道去化节奏会影响白酒企业经营预期"}],
        })
        recovered = server.recover_stock_data_from_tool_evidence(raw, "investoday", "600519", "贵州茅台")
        partial = {"blocks": [{"title": "技术面", "content": "贵州茅台技术位置需要结合量价继续观察。"}], "sources": []}
        merged = server.merge_stock_tool_evidence_into_report(partial, {}, recovered, "贵州茅台", "600519")
        titles = {item["title"] for item in merged["blocks"]}
        self.assertIn("公司定位补充", titles)
        self.assertTrue(merged["event_timeline"])
        self.assertEqual(merged["event_timeline"][0]["title"], "白酒行业渠道库存仍待观察")

    def test_keeps_score_only_and_institutional_only_snapshots_available(self):
        score_raw = "<hermes_tool_evidence>\n" + self.tool_block(
            "mcp__investoday__get_stock_score",
            {"score": 75, "financeScore": 72, "financeScoreAvg": 61, "industryScore": 68, "industryScoreAvg": 57},
        )
        score = server.recover_stock_data_from_tool_evidence(score_raw, "investoday", "688361", "中科飞测")
        self.assertTrue(score["available"])
        self.assertTrue(score["fundamentals"]["available"])
        self.assertEqual(score["fundamentals"]["score"]["financeScore"], 72)

        institutional_raw = "<hermes_tool_evidence>\n" + self.tool_block(
            "mcp__investoday__list_stock_rating_reports",
            {"records": [{"title": "机构跟踪报告", "rating": "增持", "publishDate": "2026-08-28"}]},
        )
        institutional = server.recover_stock_data_from_tool_evidence(institutional_raw, "investoday", "688361", "中科飞测")
        self.assertTrue(institutional["available"])
        self.assertTrue(institutional["institutional_view"]["available"])
        self.assertEqual(institutional["institutional_view"]["latest_reports"][0]["rating"], "增持")

    def test_recovers_tdx_structured_f10_financials_and_persisted_news_preview(self):
        raw = "<hermes_tool_evidence>\n" + "\n".join([
            self.structured_tool_block("mcp__tdx_finance__tdx_api_data", "TdxSharePCCW.tdxf10_gg_gsgk", [
                {"name": "basic_info", "rows": [{
                    "公司名称": "深圳中科飞测科技股份有限公司", "通达信研究行业": "电子-半导体",
                    "主营业务": "半导体检测和量测设备", "产品名称": "晶圆缺陷检测设备", "董事长": "陈鲁",
                }]},
                {"name": "financial_highlights", "rows": [{
                    "营业收入(元)": 941017703.76, "归母净利润(元)": -127437687.34,
                    "营业收入同比增长率(%)": 34.0149, "毛利率(%)": 46.1209, "资产负债率(%)": 38.8878,
                }]},
                {"name": "valuation_metrics", "rows": [{"市盈率(TTM)": -2608.8277, "市净率": 25.8878}]},
            ]),
            '<untrusted_tool_result source="mcp__investoday__list_entity_related_news">\n'
            '<persisted-output>Preview (first 1500 chars): {"result":"{\\"code\\":0,\\"data\\":[{\\"date\\":\\"2026-08-28 07:53:00\\",\\"title\\":\\"中科飞测融资净买入3503万元\\"}]}"}\n'
            '</untrusted_tool_result>',
        ])
        result = server.recover_stock_data_from_tool_evidence(raw, "tdx", "688361", "中科飞测")
        self.assertTrue(result["available"])
        self.assertEqual(result["company_profile"]["主营业务"], "半导体检测和量测设备")
        self.assertEqual(result["company_profile"]["核心产品"], "晶圆缺陷检测设备")
        self.assertTrue(result["fundamentals"]["available"])
        self.assertEqual(result["fundamentals"]["revenue_yoy"], 34.0149)
        self.assertEqual(result["valuation"]["pb"], 25.8878)
        self.assertEqual(result["event_timeline"][0]["title"], "中科飞测融资净买入3503万元")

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
