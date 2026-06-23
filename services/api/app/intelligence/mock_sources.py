from app.models.schemas import IntelligenceItem, MarketSnapshot


class MockCompanyUpdateSource:
    name = "company-profile-monitor"
    category = "company_updates"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 近期经营动向摘要",
                source="企业官网/公开资料模拟",
                category=self.category,
                published_at="2026-06-10",
                summary="模拟信息：公司近期重点围绕主营产品、渠道管理和品牌建设披露经营进展。",
                freshness_score=0.88,
                credibility_score=0.78,
                sentiment_score=0.18,
                tags=["经营动向", "公司资料"],
            )
        ]


class MockAnnouncementSource:
    name = "exchange-announcement-monitor"
    category = "announcements"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 公告跟踪",
                source="交易所/巨潮资讯模拟",
                category=self.category,
                published_at="2026-06-09",
                summary="模拟信息：近期公告需重点关注分红、业绩说明、股东变化、重大合同和监管问询等事项。",
                freshness_score=0.92,
                credibility_score=0.96,
                sentiment_score=0.05,
                tags=["公告", "高可信来源"],
            )
        ]


class MockNewsSource:
    name = "financial-news-monitor"
    category = "news"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 财经新闻聚合",
                source="财经媒体模拟",
                category=self.category,
                published_at="2026-06-10",
                summary="模拟信息：媒体关注点集中在行业需求、价格变化、政策环境和机构预期调整。",
                freshness_score=0.9,
                credibility_score=0.72,
                sentiment_score=-0.06,
                tags=["新闻", "行业"],
            )
        ]


class MockPatentSource:
    name = "patent-search-monitor"
    category = "patents"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 专利与研发线索",
                source="国家知识产权局/专利搜索模拟",
                category=self.category,
                published_at="2026-06-08",
                summary="模拟信息：专利线索用于观察研发方向，需结合产品落地和收入贡献判断商业价值。",
                freshness_score=0.7,
                credibility_score=0.86,
                sentiment_score=0.12,
                tags=["专利", "研发"],
            )
        ]


class MockPublicOpinionSource:
    name = "forum-sentiment-monitor"
    category = "public_opinion"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 股吧舆情情绪",
                source="股吧/社区模拟",
                category=self.category,
                published_at="2026-06-10",
                summary="模拟信息：讨论热度较高，但观点分化明显。社区内容噪声较大，应降低权重并与公告和财务数据交叉验证。",
                freshness_score=0.95,
                credibility_score=0.38,
                sentiment_score=-0.22,
                tags=["舆情", "情绪", "低可信噪声"],
            )
        ]


class MockSearchSource:
    name = "search-api-aggregator"
    category = "search_results"

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        return [
            IntelligenceItem(
                title=f"{snapshot.stock_name} 搜索结果交叉验证",
                source="Baidu/Tavily 搜索 API 模拟",
                category=self.category,
                published_at="2026-06-10",
                summary="模拟信息：搜索 API 可用于发现最新新闻、公告转载、研报摘要、监管事件和专利线索，后续需要做去重、排序和来源评级。",
                freshness_score=0.93,
                credibility_score=0.68,
                sentiment_score=0.02,
                tags=["搜索", "Tavily", "Baidu"],
            )
        ]
