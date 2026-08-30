import json
import unittest
from unittest.mock import patch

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

    def test_research_report_is_preferred_over_legacy_text_aliases(self):
        data = {
            "summary": "中科飞测摘要。",
            "content": "中科飞测短文本。",
            "research_report": {
                "title": "中科飞测深度研究",
                "content": "## 公司定位\n中科飞测主营半导体检测设备，需持续跟踪订单兑现、客户扩产节奏以及公司后续经营披露。\n\n## 技术观察\n股价与均线关系仍需结合成交量、关键支撑压力和后续价格表现确认，不能据此作出确定性判断。",
            },
        }
        recovered = server.extract_stock_research_digest(data, "中科飞测", "688361")
        self.assertEqual(recovered["title"], "中科飞测深度研究")
        self.assertIn("半导体检测设备", recovered["content"])

    @patch("server.run_picoclaw_agent_json")
    def test_v3_task_preserves_complete_final_research_report(self, run_agent):
        final_answer = "# 中科飞测股票深度分析报告\n\n中科飞测主营半导体检测设备。"
        run_agent.return_value = ({}, "hermes_invalid_json:plain text", final_answer)
        result = server.handle_stock_report_v3_generate({
            "input": {"stock_code": "688361", "stock_name": "中科飞测"},
            "instructions": ["请对中科飞测（688361）形成内容详实的完整报告。"],
            "tools": ["stock-researcher"],
        })
        self.assertIn("research_report", result)
        self.assertEqual(result["research_report"]["content"], final_answer)
        self.assertEqual(result["research_digest"], result["research_report"])
        self.assertEqual(result["agent_status"], "hermes_invalid_json:plain text")
        self.assertNotIn("stock_report_v2_generate", server.TASK_REGISTRY)
        self.assertEqual(run_agent.call_args.kwargs["timeout"], 720)
        self.assertEqual(run_agent.call_args.kwargs["max_iterations"], 8)
        self.assertEqual(run_agent.call_args.kwargs["timeout_recovery_wait_seconds"], 120)
        self.assertTrue(run_agent.call_args.kwargs["resume_stalled_session"])
        prompt = run_agent.call_args.args[0]
        self.assertEqual(prompt, "请对中科飞测（688361）形成内容详实的完整报告。")

    @patch("server.subprocess.run")
    def test_same_session_resume_uses_neutral_nudge(self, run_process):
        run_process.return_value = type("Process", (), {"stdout": "# 最终报告", "returncode": 0})()
        content = server.resume_hermes_session_for_final(["hermes"], "session-1", reasoning="low")
        self.assertEqual(content, "# 最终报告")
        self.assertEqual(run_process.call_args.args[0], ["hermes", "--reasoning", "low", "--resume", "session-1", "--oneshot", "?"])

    @patch("server.run_picoclaw_agent_json")
    def test_v3_task_does_not_publish_tool_evidence_as_a_report(self, run_agent):
        run_agent.return_value = ({}, "hermes_tool_evidence_after_timeout", "<hermes_tool_evidence>tool output</hermes_tool_evidence>")
        result = server.handle_stock_report_v3_generate({
            "input": {"stock_code": "600519", "stock_name": "贵州茅台"},
            "instructions": ["请形成完整报告。"],
        })
        self.assertEqual(result["agent_status"], "hermes_tool_evidence_after_timeout")
        self.assertNotIn("research_report", result)
        self.assertEqual(result["error"], "hermes_tool_evidence_after_timeout")

    @patch("server.hermes_dashboard_final_text")
    @patch("server.subprocess.run")
    @patch.dict("server.os.environ", {"HERMES_AGENT_CMD": "hermes"}, clear=False)
    def test_timeout_recovers_terminal_markdown_without_json(self, run_process, dashboard_text):
        run_process.side_effect = server.subprocess.TimeoutExpired(cmd="hermes", timeout=1)
        dashboard_text.return_value = "# 中科飞测深度分析\n\n这是智能体的最终 Markdown 回答。"
        with patch("server.shutil.which", return_value="hermes"):
            data, status, raw = server.run_picoclaw_agent_json(
                "管理员原始提示词", timeout=1, include_raw=True,
                recover_tool_evidence=False, timeout_recovery_wait_seconds=0,
            )
        self.assertEqual(data, {})
        self.assertEqual(status, "hermes_dashboard_text_recovered_after_timeout")
        self.assertIn("最终 Markdown", raw)


if __name__ == "__main__":
    unittest.main()
