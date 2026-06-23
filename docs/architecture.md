# 一期架构设计

## 产品边界

一期做响应式 Web 网站，优先兼容 PC 和手机浏览器。二期微信小程序复用后端 API、账号、额度、订单、报告生成和合规审查能力。

服务定位是公开信息整理、数据解释、风险提示和情景分析，不做荐股、不承诺收益、不替用户做交易决策。

## 模块划分

```text
Web / Mobile Web / Future WeChat Mini Program
        |
        v
Backend API
        |
        +-- Auth Service
        +-- Quota Service
        +-- Payment Service
        +-- Report Service
        |
        v
AI Analysis Orchestrator
        |
        +-- Market Data Source
        +-- Intelligence Collector
        |     +-- Announcements
        |     +-- News
        |     +-- Company Updates
        |     +-- Patents
        |     +-- Forum / Public Opinion
        |     +-- Baidu / Tavily Search API
        +-- Agent Provider
        +-- Compliance Guard
        |
        v
Structured Report JSON + Evidence Pack
```

## 高质量信息获取

报告质量依赖信息源覆盖、时效、可信度和交叉验证。一期先定义统一的 `IntelligenceItem` 证据结构，每条信息保留：

- `title`：标题。
- `source`：来源，例如交易所、巨潮资讯、财经媒体、企业官网、股吧、Tavily、Baidu。
- `category`：公告、新闻、企业动向、专利、舆情、搜索结果。
- `published_at`：发布时间。
- `url`：原始链接。
- `summary`：摘要。
- `freshness_score`：新鲜度评分。
- `credibility_score`：可信度评分。
- `sentiment_score`：情绪评分。
- `tags`：标签。

优先级建议：公告和交易所披露 > 公司官网和监管信息 > 主流财经媒体 > 搜索聚合结果 > 股吧和社区舆情。

## 后端接口建议

- `GET /health`：健康检查。
- `GET /api/stocks/search?q=`：股票搜索。
- `GET /api/stocks/{stock_code}/snapshot`：行情快照。
- `GET /api/intelligence/{stock_code}`：情报证据包。
- `GET /api/quota`：当前用户额度。
- `POST /api/reports`：创建报告。
- `GET /api/reports/{id}`：读取报告，后续实现。
- `POST /api/payments/orders`：创建支付订单，后续实现。

## Agent Provider 抽象

生产环境不要把业务写死到某一个 Agent。后端只依赖统一接口：

```python
class AnalysisProvider(Protocol):
    async def generate_sections(self, request, market_snapshot, intelligence):
        ...
```

可替换实现：

- `MockAnalysisProvider`：本地开发和演示。
- `OpenClawProvider`：预留 OpenClaw HTTP/RPC 对接。
- `OpenAIAgentProvider`：后续可接 OpenAI Agent + MCP tools。
- `LangGraphProvider`：后续可接自研工作流。

## 数据源建议

一期建议先做 A 股：

- 行情与财务：AkShare + Tushare Pro。
- 公告：巨潮资讯、交易所公告。
- 新闻：主流财经媒体、Baidu Search API、Tavily Search API。
- 专利：国家知识产权局、第三方专利检索 API。
- 舆情：东方财富股吧、雪球等社区，低权重纳入。
- 搜索：Baidu 和 Tavily 作为补充发现层，不作为唯一事实来源。

## 报告生成流程

1. 校验股票代码和用户额度。
2. 获取行情、财务和估值数据。
3. 采集公告、新闻、企业动向、专利、舆情和搜索结果。
4. 对情报做去重、来源评级、时效评分、情绪评分和交叉验证。
5. 调用 Agent Provider 生成结构化分析。
6. 使用 Pydantic 校验报告结构。
7. 合规审查与改写。
8. 保存报告、证据包和额度扣减记录。
9. 返回前端渲染。

## 小程序预留

一期必须保留：

- API-first，不把业务逻辑写死在 Web 页面。
- 报告和证据包保存为结构化 JSON，而不是只保存 HTML。
- 用户身份支持多登录方式，二期可加微信 OpenID/UnionID。
- 支付模块做适配层，Web 支付和小程序支付分开实现。
- 手机浏览器交互优先，方便二期迁移到小程序。
