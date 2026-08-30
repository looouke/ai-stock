import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.stock_report_quality import publish_stock_report, sanitize_public_stock_report
from app.services.stock_analysis_service import StockAnalysisService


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

    def test_v3_raw_final_report_preserves_agent_markdown(self):
        content = "# 中科飞测研究\n\n建议立即买入仅用于测试原文保真。\n\n<code>原始结论</code>"
        payload = {
            "stock": {"stock_name": "中科飞测", "stock_code": "688361"},
            "report_mode": "v3_agent_final_raw",
            "research_report": {"title": "智能体研究综述", "content": content, "source": "agent_final_raw", "confidence": "agent_final"},
            "blocks": [{"title": "旧区块", "content": "不应展示"}],
            "agent_raw_content": "private audit copy",
            "_audit_payload": {"agent_raw_content": "private audit copy"},
        }
        public = sanitize_public_stock_report(payload)
        self.assertEqual(public["research_report"]["content"], content)
        self.assertEqual(public["research_digest"]["content"], content)
        self.assertEqual(public["blocks"], [])
        self.assertNotIn("agent_raw_content", public)

    def test_personalization_context_keeps_complete_v3_research_report(self):
        report_body = "# 中科飞测深度研究\n\n" + ("完整研究正文。" * 400)
        context = StockAnalysisService._personalization_context(
            {"position_percent": 35, "profit_loss_percent": -8},
            {
                "stock": {"stock_name": "中科飞测", "stock_code": "688361"},
                "research_report": {
                    "title": "智能体研究综述",
                    "content": report_body,
                    "source": "agent_final_raw",
                },
            },
        )
        self.assertEqual(context["research_report"]["content"], report_body)
        self.assertEqual(context["research_report"]["source"], "agent_final_raw")

    def test_personalization_uses_its_own_admin_prompt_and_skill_route(self):
        captured = {}

        class FakeClient:
            async def run_task(self, task, input_payload, output_schema, tools, instructions):
                captured.update({
                    "task": task,
                    "input": input_payload,
                    "tools": tools,
                    "instructions": instructions,
                })
                return {"overview": "结合完整研究报告，当前持仓需要关注波动与集中度风险。"}

        class FakeContentService:
            def get_agent_settings(self):
                return SimpleNamespace(timeout_seconds=150)

            def get_agent_task_prompt(self, module):
                self.module = module
                return SimpleNamespace(
                    enabled=True,
                    task_name="stock_personalized_review",
                    prompt="根据完整研究报告生成私有持仓复评。",
                    tools=["duan-yongping-investor"],
                )

        service = object.__new__(StockAnalysisService)
        service._content_service = FakeContentService()
        body = "# 完整研究报告\n\n公司基本面、技术趋势与风险事项。"
        with patch("app.services.stock_analysis_service.create_agent_client", return_value=FakeClient()):
            result = asyncio.run(service._run_personalization_agent(
                {"position_percent": 40, "profit_loss_percent": 6},
                {"stock": {"stock_name": "中科飞测", "stock_code": "688361"}, "research_report": {"content": body}},
            ))

        self.assertEqual(service._content_service.module, "stock_personalization")
        self.assertEqual(captured["task"], "stock_personalized_review")
        self.assertEqual(captured["instructions"], ["根据完整研究报告生成私有持仓复评。"])
        self.assertEqual(captured["tools"], ["duan-yongping-investor"])
        self.assertEqual(captured["input"]["research_report"]["content"], body)
        self.assertEqual(result["report_mode"], "ai_research")

    def test_master_review_context_keeps_complete_v3_research_report(self):
        body = "# 中科飞测完整报告\n\n" + ("深度研究内容。" * 6000) + "\n\n报告末尾结论。"
        context = StockAnalysisService._master_review_context({
            "stock": {"stock_name": "中科飞测", "stock_code": "688361"},
            "research_report": {"title": "智能体研究综述", "content": body},
        })
        self.assertEqual(context["research_report"]["content"], body)
        self.assertTrue(context["research_report"]["content"].endswith("报告末尾结论。"))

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

    def test_keeps_clean_research_digest_and_strips_audit_fields(self):
        raw = {
            "blocks": [{"title": "技术位置", "content": "中科飞测现价低于MA20，短期趋势仍需结合成交量确认。"}],
            "research_digest": {
                "title": "研究综述",
                "content": "## 公司与行业\n中科飞测主营半导体检测设备，行业需求与订单兑现需要结合公司后续披露核验。\n\n## 技术观察\n当前价格位置低于MA20，短期波动风险仍需结合成交量和后续走势确认。",
                "source": "agent_final",
                "confidence": "supported",
            },
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertEqual(report["research_digest"]["source"], "agent_final")
        self.assertEqual(report["research_report"]["source"], "agent_final")
        self.assertIn("半导体检测设备", report["research_digest"]["content"])
        public = sanitize_public_stock_report({"stock": {"stock_name": "中科飞测", "stock_code": "688361"}, **report, "agent_raw_content": "private"})
        self.assertIn("research_digest", public)
        self.assertIn("research_report", public)
        self.assertNotIn("agent_raw_content", public)
        self.assertNotIn("rejected_digest", public["quality"])

    def test_rejects_noisy_research_digest(self):
        raw = {
            "research_digest": {
                "content": "<hermes_tool_evidence> retrieved_entities 数组与返回数据结构，调用 /v1/rag-entity-retrieve。中科飞测。",
                "source": "dashboard_recovery",
            },
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        self.assertIsNone(report["research_digest"])
        self.assertEqual(report["quality"]["rejected_digest"], "包含工具、技能或搜索页面噪声")

    def test_research_report_keeps_clean_paragraphs_and_removes_noise(self):
        raw = {
            "research_report": {
                "title": "中科飞测深度研究",
                "content": "## 公司定位\n中科飞测主营半导体检测设备，业务进展仍需结合后续披露核验。\n\n<hermes_tool_evidence> retrieved_entities 数组与返回数据结构，调用 /v1/rag-entity-retrieve。\n\n## 技术观察\n当前价格低于 MA20，短期趋势偏谨慎，需结合成交量确认修复强度。\n\n建议立即买入中科飞测。",
            }
        }
        report = publish_stock_report(raw, self.verified, "中科飞测", "688361")
        content = report["research_report"]["content"]
        self.assertIn("半导体检测设备", content)
        self.assertIn("技术观察", content)
        self.assertNotIn("retrieved_entities", content)
        self.assertNotIn("立即买入", content)
        self.assertEqual(report["research_report"], report["research_digest"])

    def test_keeps_entity_scoped_news_without_company_name_in_headline(self):
        raw = {
            "event_timeline": [{
                "date": "2026-08-28", "type": "watch", "title": "白酒行业渠道库存仍待观察",
                "summary": "行业需求与渠道去化节奏会影响白酒企业经营预期。",
                "source_url": "https://www.sse.com.cn/disclosure/listedinfo/announcement/", "provider": "investoday",
            }],
        }
        report = publish_stock_report(raw, self.verified, "贵州茅台", "600519")
        self.assertEqual(report["event_timeline"][0]["title"], "白酒行业渠道库存仍待观察")
        self.assertEqual(report["event_timeline"][0]["source_url"], "https://www.sse.com.cn/disclosure/listedinfo/announcement/")

    def test_keeps_f10_profile_and_related_news_after_public_republish(self):
        payload = {
            "stock": {"stock_name": "中科飞测", "stock_code": "688361"},
            "agent_status": "hermes_ok",
            "company_profile": {
                "available": True, "provider": "investoday", "industry": "半导体设备",
                "公司介绍": "中科飞测面向集成电路制造提供检测和量测设备。",
                "主营业务": "半导体质量控制设备的研发、生产与销售。",
                "核心产品": "无图形晶圆缺陷检测设备、图形晶圆缺陷检测设备。",
            },
            "event_timeline": [{
                "date": "2026-08-28", "type": "watch", "title": "半导体设备行业订单节奏值得跟踪",
                "summary": "中科飞测所在产业链的资本开支与订单兑现会影响经营预期。", "provider": "investoday",
            }],
            "blocks": [{"title": "技术位置", "content": "中科飞测的均线与成交量变化仍需结合后续走势确认。"}],
            "sources": self.verified["sources"],
        }
        public = sanitize_public_stock_report(payload)
        company = next(item for item in public["blocks"] if item["title"] == "公司概况")
        self.assertIn("半导体质量控制设备", company["body"])
        self.assertIn("核心产品", company["body"])
        self.assertEqual(public["event_timeline"][0]["title"], "半导体设备行业订单节奏值得跟踪")

    def test_valuation_and_score_only_evidence_populates_standard_financial_modules(self):
        normalized = StockAnalysisService._normalize_mcp_snapshot({
            "available": True,
            "data_as_of": "2026-08-28",
            "valuation": {"pe_ttm": 61.2, "pb": 7.8, "ps_ttm": 12.4},
            "fundamentals": {
                "score": {
                    "financeScore": 72,
                    "financeScoreAvg": 61,
                    "industryScore": 68,
                    "industryScoreAvg": 57,
                },
            },
            "company_profile": {"composite_score": 75},
        }, "investoday")
        fundamentals = normalized["fundamentals"]
        self.assertTrue(fundamentals["available"])
        self.assertTrue(fundamentals["valuation"]["available"])
        self.assertEqual(fundamentals["valuation"]["pe_ttm"], 61.2)

        report = publish_stock_report({}, normalized, "中科飞测", "688361")
        blocks = {item["title"]: item["body"] for item in report["blocks"]}
        self.assertIn("基本面与估值", blocks)
        self.assertIn("PE(TTM) 61.2", blocks["基本面与估值"])
        self.assertIn("研究评分与行业位置", blocks)
        self.assertIn("综合评分 75", blocks["研究评分与行业位置"])


if __name__ == "__main__":
    unittest.main()
