from pydantic import BaseModel, Field, field_validator


class PersonalizedContext(BaseModel):
    position_percent: int = Field(default=0, ge=0, le=100)
    profit_loss_percent: int = Field(default=0, ge=-100, le=300)


class ReportRequest(BaseModel):
    stock_code: str = Field(min_length=1, max_length=24)
    market: str = "CN"
    is_paid_user: bool = False
    personalized: PersonalizedContext | None = None


class MarketSnapshot(BaseModel):
    stock_code: str
    stock_name: str
    last_price: float
    change_percent: float
    turnover: str
    pe_ttm: float | None = None


class IntelligenceItem(BaseModel):
    title: str
    source: str
    category: str
    published_at: str | None = None
    url: str | None = None
    summary: str
    freshness_score: float = Field(ge=0, le=1)
    credibility_score: float = Field(ge=0, le=1)
    sentiment_score: float = Field(default=0, ge=-1, le=1)
    tags: list[str] = Field(default_factory=list)


class IntelligenceBrief(BaseModel):
    company_updates: list[IntelligenceItem] = Field(default_factory=list)
    announcements: list[IntelligenceItem] = Field(default_factory=list)
    news: list[IntelligenceItem] = Field(default_factory=list)
    patents: list[IntelligenceItem] = Field(default_factory=list)
    public_opinion: list[IntelligenceItem] = Field(default_factory=list)
    search_results: list[IntelligenceItem] = Field(default_factory=list)
    sentiment_label: str = "neutral"
    sentiment_score: float = Field(default=0, ge=-1, le=1)
    source_count: int = 0


class ReportSection(BaseModel):
    title: str
    body: str


class ReportResponse(BaseModel):
    report_id: str
    status: str
    stock: MarketSnapshot
    summary: str
    sections: list[ReportSection]
    intelligence: IntelligenceBrief
    personalized_analysis: str | None = None
    risk_factors: list[str]
    disclaimer: str
    compliance_status: str


class QuestionRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)


class RegistrationRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    referral_code: str = Field(default="", max_length=64)


class QuestionResponse(BaseModel):
    answer_id: str
    status: str
    answer: str
    remaining_today: int | None
    disclaimer: str
    compliance_status: str


class MemberStatusUpdate(BaseModel):
    status: str = Field(pattern="^(free|paid|suspended)$")
    expires_at: str | None = Field(default=None, max_length=40)
    note: str = Field(default="", max_length=500)


class MemberPointsAdjust(BaseModel):
    delta: int = Field(ge=-100000, le=100000)
    note: str = Field(min_length=1, max_length=500)


class MemberBenefitAdjust(BaseModel):
    feature: str = Field(pattern="^(stock|question|screening)$")
    units: int = Field(ge=-100, le=100)
    note: str = Field(min_length=1, max_length=500)


class MemberExchangeRule(BaseModel):
    feature: str = Field(pattern="^(stock|question|screening)$")
    enabled: bool = True
    cost: int = Field(ge=1, le=100000)
    units: int = Field(ge=1, le=100)


class MemberExchangeRulesUpdate(BaseModel):
    rules: list[MemberExchangeRule] = Field(default_factory=list)


class MemberRedeemRequest(BaseModel):
    feature: str = Field(pattern="^(stock|question|screening)$")


class CardCodeRedeemRequest(BaseModel):
    code: str = Field(min_length=8, max_length=80)


class MembershipPlanUpdate(BaseModel):
    plan_id: str = Field(pattern="^(monthly|quarterly|yearly)$")
    enabled: bool


class MembershipPlansUpdate(BaseModel):
    plans: list[MembershipPlanUpdate] = Field(default_factory=list)


class CardCodeBatchCreate(BaseModel):
    plan_id: str = Field(pattern="^(monthly|quarterly|yearly)$")
    quantity: int = Field(ge=1, le=10000)
    note: str = Field(default="", max_length=500)


class CardCodeDisableRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class MarketGuessPredictionRequest(BaseModel):
    direction: str = Field(pattern="^(bull|bear)$")


class ScreeningRequest(BaseModel):
    market_cap: str = Field(default="large", max_length=30)
    valuation: str = Field(default="low", max_length=30)
    profit: str = Field(default="cashflow", max_length=30)
    momentum: str = Field(default="steady", max_length=30)
    industry: str = Field(default="all", max_length=30)


class EmailSubscriptionRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    is_paid_user: bool = False
    stock_pool: list[str] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str) -> str:
        if "@" not in value or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("invalid email address")
        return value


class EmailSubscriptionResponse(BaseModel):
    subscription_id: str
    status: str
    email: str
    daily_report_limit: int
    message: str


class CalendarEvent(BaseModel):
    id: str
    date: str
    time: str
    category: str
    title: str
    summary: str
    impact: str = "neutral"
    importance: int = Field(default=3, ge=1, le=5)
    confidence: str = "medium"
    source_count: int = Field(default=1, ge=0)
    source_quality: str = "aggregated"
    source_name: str
    source_url: str | None = None
    collection_channel: str = ""
    evidence_source_name: str | None = None
    collection_run_id: str | None = None
    tags: list[str] = Field(default_factory=list)


class AdminCalendarNewsItem(CalendarEvent):
    item_kind: str = "news"
    status: str = "draft"
    selected: bool = False
    review_note: str | None = None
    collected_at: str | None = None


class AdminCalendarNewsResponse(BaseModel):
    date: str
    count: int
    items: list[AdminCalendarNewsItem] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)
    collection_run_id: str | None = None
    enabled_channels: list[str] = Field(default_factory=list)
    channel_results: list[dict[str, object]] = Field(default_factory=list)


class AdminCalendarNewsUpdate(BaseModel):
    title: str | None = None
    summary: str | None = None
    source_url: str | None = None
    category: str | None = None
    time: str | None = None
    impact: str | None = None
    importance: int | None = Field(default=None, ge=1, le=5)
    confidence: str | None = None
    source_count: int | None = Field(default=None, ge=0)
    source_quality: str | None = None
    tags: list[str] | None = None
    item_kind: str | None = None


class AdminCalendarBulkAction(BaseModel):
    ids: list[str] = Field(default_factory=list)


class AdminCalendarActionResponse(BaseModel):
    status: str
    affected: int
    message: str


class AdminAgentSettings(BaseModel):
    enabled: bool = False
    provider: str = "http_task"
    protocol: str = "json_http"
    endpoint: str = ""
    command: str = ""
    model: str = ""
    api_key: str = ""
    timeout_seconds: int = Field(default=90, ge=5, le=300)
    calendar_collect_task: str = "calendar_news_collect"
    calendar_summary_task: str = "calendar_summary_generate"
    market_analysis_task: str = "market_analysis"
    stock_analysis_task: str = "stock_report_v2_generate"
    question_answer_task: str = "financial_question_answer"
    stock_screening_task: str = "stock_screening"


class AdminAgentTaskPromptConfig(BaseModel):
    module: str
    label: str
    task_name: str
    tools: list[str] = Field(default_factory=list)
    prompt: str = ""
    output_usage: str = ""
    enabled: bool = True


class AdminAgentTaskPromptResponse(BaseModel):
    count: int
    items: list[AdminAgentTaskPromptConfig] = Field(default_factory=list)


class AdminAgentStatus(BaseModel):
    configured: bool
    ok: bool
    message: str


class AdminMarketSchedulerSettings(BaseModel):
    enabled: bool


class AdminCalendarSchedulerSettings(BaseModel):
    enabled: bool


class AdminMarketChartSettings(BaseModel):
    provider: str = "eastmoney"
    stock_research_provider: str = "tushare"
    mcp_source: str = "investoday"
    cache_seconds: int = Field(default=300, ge=30, le=3600)
    intraday_cache_seconds: int = Field(default=60, ge=15, le=600)
    tushare_token: str | None = Field(default=None, max_length=256)
    stock_public_fallback_enabled: bool = True
    stock_a_data_fallback_enabled: bool = True


class AdminAIContentItem(BaseModel):
    id: str
    module: str
    title: str
    summary: str
    body: str
    status: str = "draft"
    source: str = "Agent"
    target_ref: str = ""
    task_name: str = ""
    risk_level: str = "low"
    compliance_note: str = "待审核"
    payload: dict = Field(default_factory=dict)
    created_at: str
    updated_at: str


class AdminAIContentResponse(BaseModel):
    count: int
    items: list[AdminAIContentItem] = Field(default_factory=list)


class AdminAIContentUpdate(BaseModel):
    title: str | None = None
    summary: str | None = None
    body: str | None = None
    risk_level: str | None = None
    compliance_note: str | None = None


class AdminMarketReportGenerateRequest(BaseModel):
    report_date: str = ""
    session: str = "收盘"
    force: bool = False


class AdminAIContentCreate(BaseModel):
    module: str
    title: str
    summary: str
    body: str
    target_ref: str = ""
    task_name: str = ""
    risk_level: str = "low"


class AdminAIContentGenerateRequest(BaseModel):
    module: str = "market"
    target_ref: str = ""


class FixedPageSource(BaseModel):
    id: str
    name: str
    url: str
    page_type: str = "list"
    source_quality: str = "professional"
    enabled: bool = True
    max_items: int = Field(default=5, ge=1, le=20)
    note: str = ""

    @field_validator("page_type")
    @classmethod
    def validate_page_type(cls, value: str) -> str:
        if value not in {"list", "article"}:
            raise ValueError("page_type must be list or article")
        return value

    @field_validator("source_quality")
    @classmethod
    def validate_source_quality(cls, value: str) -> str:
        if value not in {"official", "professional", "aggregated", "unverified"}:
            raise ValueError("invalid source_quality")
        return value


class AdminCalendarCollectionSettings(BaseModel):
    tavily_enabled: bool = True
    baidu_enabled: bool = True
    agent_enabled: bool = False
    fixed_page_sources_enabled: bool = False
    fixed_page_sources: list[FixedPageSource] = Field(default_factory=list)
    openclaw_search_enabled: bool = False
    collection_query_template: str = "{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析 重要事项"
    tavily_query_template: str = "{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析 重要事项"
    baidu_query_template: str = "搜索{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析 重要事项，返回重要新闻来源"
    agent_query_template: str = "{date} A股 财经日历 宏观数据 政策 交易所公告 公司新闻 市场要闻"
    openclaw_query_template: str = "{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析 重要事项"
    openclaw_engines: str = "baidu,sogou,toutiao,wechat,bing-cn,google,duckduckgo,brave,wolframalpha"
    dedupe_enabled: bool = True
    dedupe_strategy: str = "url_or_title"
    max_results_per_source: int = Field(default=8, ge=1, le=20)
    auto_review_limit: int = Field(default=6, ge=1, le=20)
    min_importance: int = Field(default=3, ge=1, le=5)
    min_source_quality: str = "aggregated"
    min_title_length: int = Field(default=8, ge=1, le=60)
    require_source_url: bool = True


class SearchLink(BaseModel):
    engine_id: str
    engine_name: str
    region: str
    query: str
    url: str


class SearchLinksResponse(BaseModel):
    query: str
    count: int
    links: list[SearchLink] = Field(default_factory=list)


class CalendarSummary(BaseModel):
    date: str
    session: str
    headline: str
    bullets: list[str] = Field(default_factory=list)

class CalendarEventsResponse(BaseModel):
    date: str
    count: int
    events: list[CalendarEvent] = Field(default_factory=list)

class CalendarRangeItem(BaseModel):
    date: str
    count: int
    headline: str

class CalendarRangeResponse(BaseModel):
    start: str
    end: str
    dates: list[CalendarRangeItem] = Field(default_factory=list)
