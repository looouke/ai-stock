from app.models.schemas import IntelligenceBrief, MarketSnapshot, ReportRequest, ReportSection


class MockAnalysisProvider:
    async def generate_sections(
        self,
        request: ReportRequest,
        market_snapshot: MarketSnapshot,
        intelligence: IntelligenceBrief,
    ) -> tuple[str, list[ReportSection], list[str], str | None]:
        summary = (
            f"{market_snapshot.stock_name} 当前报告基于 {intelligence.source_count} 条模拟情报和行情数据生成。"
            "生产环境会接入公告、新闻、专利、搜索和股吧舆情等来源，再由 Agent 做交叉验证和结构化分析。"
        )
        sections = [
            ReportSection(title="财务质量", body="重点观察收入增速、利润率、经营现金流和资产负债结构，避免只看单期利润变化。"),
            ReportSection(title="最新动向", body="结合公告、新闻和搜索结果，优先识别高可信来源中的经营变化、产品进展、监管事项和重大合同。"),
            ReportSection(title="专利与创新", body="专利信息可用于观察研发方向和技术储备，但需要与商业化进展、收入贡献和竞争格局一起判断。"),
            ReportSection(title="舆情情绪", body=f"当前模拟舆情标签为 {intelligence.sentiment_label}，情绪只能作为市场关注度参考，不能替代基本面分析。"),
            ReportSection(title="估值水平", body="估值应结合历史区间、行业位置、盈利增速和市场风险偏好综合判断。"),
            ReportSection(title="技术观察", body="技术面只作为观察工具，可关注成交量、均线结构和关键价格区间变化。"),
        ]
        risks = ["市场波动风险", "数据延迟或缺失风险", "AI 生成内容可能存在错误", "单一股票集中持仓风险", "网络舆情噪声风险"]
        personalized = None
        if request.is_paid_user and request.personalized:
            ctx = request.personalized
            personalized = (
                f"当前持仓占比 {ctx.position_percent}%，盈亏 {ctx.profit_loss_percent}%。"
                "请重点评估该股票波动对账户整体净值的影响，并结合自身风险承受能力独立判断。"
            )
        return summary, sections, risks, personalized
