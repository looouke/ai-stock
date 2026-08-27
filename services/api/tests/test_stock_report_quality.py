import unittest

from app.services.stock_report_quality import publish_stock_report, sanitize_public_stock_report


class StockReportQualityTests(unittest.TestCase):
    def setUp(self):
        self.verified = {
            "market_snapshot": {"available": True, "provider": "quote", "last_price": 338.99},
            "technical": {"available": True, "provider": "quote", "ma": {"20": 344.23}, "rsi": {"rsi6": 26.6}},
            "fundamentals": {"available": True, "provider": "mcp", "revenue_yoy": 18.2, "valuation": {"pe_ttm": 42.1}},
            "event_timeline": [],
            "sources": [{"title": "中科飞测年度报告", "source_name": "交易所", "url": "https://example.com/688361-report.pdf"}],
        }

    def test_rejects_tool_manual_search_noise_and_mojibake(self):
        raw = {
            "blocks": [
                {"title": "公司研究", "content": "中科飞测主营半导体检测设备，营收与利润变化需要结合财报核验。"},
                {"title": "Architecture", "content": "启动、停止、热加载（新增任务后无需重启）、健康检查。"},
                {"title": "搜索内容", "content": "其他用户也在关注：中科飞测(688361)现在的股价是多少？股票论坛。"},
                {"title": "乱码", "content": "Ӫ빹 ʲծ ֽ ҵԤ 688361 ??????????"},
            ]
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual(len(report["blocks"]), 1)
        self.assertEqual(len(report["quality"]["rejected_blocks"]), 3)
        rendered = str(report["blocks"])
        self.assertNotIn("Architecture", rendered)
        self.assertNotIn("其他用户", rendered)
        self.assertNotIn("Ӫ빹", rendered)

    def test_builds_compliant_structured_core_summary(self):
        raw = {
            "summary": "中科飞测技术面偏弱，但公司业务与财务增长仍需结合后续公告持续验证。",
            "blocks": [{"type": "narrative", "title": "基本面与估值", "content": "事实：中科飞测营收同比增长。判断：估值需要结合盈利兑现情况评估。"}],
            "core_summary": {
                "overall_view": "偏谨慎",
                "conclusion": "建议立即卖出中科飞测，目标价300元。",
                "news_view": "近期公司公告仍需核验。",
                "technical_view": "现价位于MA20下方，技术趋势偏弱。",
                "fundamental_view": "营收增长，但估值消化依赖利润兑现。",
                "risk_level": "较高",
                "conditional_guidance": ["若量价继续转弱，则应优先评估波动风险。"],
            },
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        core = report["core_summary"]
        self.assertEqual(core["overall_view"], "偏谨慎")
        self.assertNotIn("卖出", core["conclusion"])
        self.assertNotIn("目标价", core["conclusion"])
        self.assertTrue(core["conditional_guidance"])

    def test_public_report_strips_audit_payload(self):
        payload = {
            "stock": {"stock_name": "中科飞测", "stock_code": "688361"},
            "blocks": [{"title": "技术面", "content": "中科飞测现价位于MA20下方，技术趋势偏弱。"}],
            "sources": self.verified["sources"],
            "_audit_payload": {"agent_raw_content": "SKILL.md secret"},
            "agent_raw_content": "tool transcript",
            "agent_extensions": {"Architecture": "health check"},
            "cached_agent_evidence": {"blocks": [{"title": "Architecture", "content": "健康检查"}]},
            **self.verified,
        }
        public = sanitize_public_stock_report(payload)
        self.assertNotIn("_audit_payload", public)
        self.assertNotIn("agent_raw_content", public)
        self.assertNotIn("agent_extensions", public)
        self.assertNotIn("cached_agent_evidence", public)
        self.assertEqual(public["quality"]["rejected_blocks"], [])
        self.assertEqual(len(public["blocks"]), 1)

    def test_status_message_never_becomes_core_conclusion(self):
        raw = {
            "summary": "已生成 中科飞测 的事实数据报告。当前展示已接入的行情、技术及可用研究模块；缺失模块和智能体归纳结果标记为待验证。",
            "blocks": [{"title": "技术面", "content": "中科飞测现价位于MA20下方，技术趋势偏弱。"}],
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertNotIn("已生成", report["core_summary"]["conclusion"])
        self.assertIn("综合判断", report["core_summary"]["conclusion"])

    def test_timeout_report_keeps_verified_modules(self):
        verified = {
            **self.verified,
            "company_profile": {"available": True, "industry": "半导体设备", "major_business": "检测设备"},
            "institutional_view": {"available": True, "latest_reports": [{"rating": "增持"}]},
        }
        raw = {
            "agent_status": "hermes_timeout",
            "blocks": [{"title": "消息与事件", "content": "事实：中科飞测近期公告与行业事件需要结合正式披露持续核验。"}],
        }
        report = publish_stock_report(raw, verified, "中科飞测", "688361")
        titles = {item["title"] for item in report["blocks"]}
        self.assertIn("行情快照", titles)
        self.assertIn("技术与量价", titles)
        self.assertIn("基本面与估值", titles)
        self.assertIn("公司概况", titles)
        self.assertIn("机构观点", titles)

    def test_rejects_page_chrome_placeholders_and_bridge_docs(self):
        raw = {
            "blocks": [
                {"title": "比较", "content": "中科飞测 688361 与热门股票比较"},
                {"title": "实时热点", "content": "立即开户 添加自选 模拟交易 688361"},
                {"title": "行情模板", "content": "中科飞测 @open@ @volume@ @amount@"},
                {"title": "接口文档", "content": "API Bridge POST /task registered tasks Full market reports can take longer"},
                {"title": "公司业务", "content": "中科飞测主营半导体检测设备，后续需结合订单、营收和利润兑现情况持续核验。"},
            ]
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual([item["title"] for item in report["blocks"]], ["公司业务"])
        self.assertEqual(len(report["quality"]["rejected_blocks"]), 4)

    def test_accepts_single_string_conditional_guidance(self):
        raw = {
            "core_summary": {
                "overall_view": "中性",
                "conclusion": "中科飞测的技术位置与估值约束需要结合后续业绩继续核验。",
                "technical_view": "价格与均线位置仍需观察。",
                "fundamental_view": "盈利与估值匹配度仍需观察。",
                "news_view": "近期公告影响仍需核验。",
                "risk_level": "中",
                "conditional_guidance": "若业绩未能匹配估值，则应优先评估估值消化风险。",
            },
            "blocks": [{"title": "公司研究", "content": "中科飞测主营半导体检测设备，财务兑现情况需要持续核验。"}],
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual(report["core_summary"]["conditional_guidance"], ["若业绩未能匹配估值，则应优先评估估值消化风险。"])

    def test_rejects_stock_tool_schema_even_with_finance_terms(self):
        raw = {
            "blocks": [
                {
                    "title": "返回数据结构",
                    "content": "证券类返回 retrieved_entities 数组，每项包含 entity_code、entity_name、entity_type、entity_setcode 和 aliases。",
                },
                {
                    "title": "参数说明",
                    "content": '{"$schema":"http://json-schema.org","properties":{"range":{"type":"string"}},"required":["range"]}',
                },
                {
                    "title": "工具说明",
                    "content": '期货使用 range="QH"，期权使用 range="QQ"，调用 /v1/rag-entity-retrieve。',
                },
                {
                    "title": "技术位置",
                    "content": "中科飞测现价低于 MA20，短期技术位置偏弱，仍需结合成交量和后续价格确认。",
                },
            ]
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual([item["title"] for item in report["blocks"]], ["技术位置"])
        self.assertEqual(len(report["quality"]["rejected_blocks"]), 3)
        rendered = str(report["blocks"])
        self.assertNotIn("retrieved_entities", rendered)
        self.assertNotIn("$schema", rendered)

    def test_rejects_bridge_readme_and_unrelated_summary(self):
        raw = {
            "summary": "该节点会影响市场对货币政策和银行负债成本的预期。",
            "blocks": [
                {"title": "PicoClaw / Generic LLM Compatibility", "content": "export PICOCLAW_AGENT_CMD=x; the command prints strict JSON to stdout."},
                {"title": "WSL2 Migration", "content": "Set HERMES_AGENT_CMD and start api-bridge/server.py on port 8765."},
                {"title": "Standard Response Contract", "content": "All tasks return strict JSON with registered tasks and handlers/example_hello_world.py."},
            ],
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertGreaterEqual(len(report["blocks"]), 3)
        self.assertEqual(len(report["quality"]["rejected_blocks"]), 3)
        self.assertIn("中科飞测", report["core_summary"]["conclusion"])
        self.assertNotIn("货币政策", report["core_summary"]["conclusion"])

    def test_rejects_skill_manual_and_credential_instructions(self):
        raw = {
            "blocks": [
                {"title": "百度财经搜索 Skill", "content": "基于超哥方法论，使用 qianfan.baidubce.com API。"},
                {"title": "API 信息", "content": "Authorization: Bearer {API_KEY}，配置 BAIDU_API_KEY。"},
                {"title": "决策流程", "content": "先运行 investoday-api list 浏览接口，再运行 search-api。"},
            ],
            "sources": [{"title": "Endpoint", "url": "https://qianfan.baidubce.com/v2/ai_search/web_summary"}],
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertGreaterEqual(len(report["blocks"]), 3)
        self.assertFalse(any("qianfan" in item["url"] for item in report["sources"]))

    def test_limited_sources_remain_publishable_and_public(self):
        raw = {
            "blocks": [{"title": "公司研究", "content": "中科飞测主营半导体检测设备，业务进展仍应结合后续披露持续核验。"}],
            "sources": self.verified["sources"],
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual(report["source_coverage"], "limited")
        public = sanitize_public_stock_report({"stock": {"stock_name": "中科飞测", "stock_code": "688361"}, **report})
        self.assertEqual(public["source_coverage"], "limited")
        self.assertTrue(public["quality"]["publishable"])


if __name__ == "__main__":
    unittest.main()
