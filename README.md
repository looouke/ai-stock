# AI 股票分析服务

一期目标：先交付一个响应式 Web 站点原型和可插拔后端骨架，用于验证“股票代码输入 -> 高质量信息获取 -> AI 结构化报告 -> 合规提示 -> 会员额度”的完整闭环。

## 当前包含

- `apps/web/`：可直接打开的 PC/移动端静态 Web 页面，包含首页、财经日历、大盘、个股、会员、登录、注册页面。
- `apps/web/app.js`：前端交互脚本，已接入财经日历后端 API，并保留本地兜底数据。
- `services/api/`：FastAPI 后端，包含报告、问答、订阅、情报、财经日历等接口骨架。
- `services/api/app/services/calendar_sources.py`：财经日历真实新闻源接入骨架，当前支持 Tavily 搜索 API。
- `docs/architecture.md`：一期架构与二期微信小程序预留说明。
- `docs/compliance.md`：合规边界与免责声明。

## 快速体验前端

直接用浏览器打开：

```text
C:\Users\swork\Documents\ai股票分析\apps\web\index.html
```

## 后端本地运行

```powershell
cd C:\Users\swork\Documents\ai股票分析\services\api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

如果使用 Codex bundled Python，可运行：

```powershell
$env:PYTHONPATH='C:\Users\swork\Documents\ai股票分析\services\api'
& 'C:\Users\swork\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\Scripts\uvicorn.exe' app.main:app --host 127.0.0.1 --port 8000
```

接口文档：

```text
http://127.0.0.1:8000/docs
```

## 财经日历 API

- `GET /api/calendar/events?date=2026-06-11`
- `GET /api/calendar/summary?date=2026-06-11`
- `GET /api/calendar/range?start=2026-06-10&end=2026-06-17`
- `GET /api/calendar/summary/today`

默认使用本地样例数据。接入真实新闻搜索时设置：

```powershell
$env:CALENDAR_NEWS_PROVIDER='tavily'
$env:TAVILY_API_KEY='你的 Tavily API Key'
```

无 API Key 或搜索失败时，系统会继续使用本地兜底数据，保证页面可用。

## 管理员后台

后台页面：

```text
C:\Users\swork\Documents\ai股票分析\apps\web\admin.html
```

原型管理员令牌：

```text
dev-admin
```

财经日历后台工作流：

1. 点击“采集新闻”，系统从 Tavily / 百度等搜索源抓取新闻，先进入后台采集池。
2. 管理员可以按日期、状态、搜索来源、关键词筛选新闻。
3. 管理员可以编辑新闻标题、链接、摘要。
4. 勾选新闻后点击“批量上架”，前台财经日历才会展示这些新闻。
5. 对已展示新闻点击“下架”或“批量下架”，前台会移除对应新闻。
6. 点击“自动审核”，系统按内置规则自动筛选并上架。

后台“采集设置”可以控制：

- Tavily / 百度搜索源是否启用。
- OpenClaw 多引擎搜索入口是否启用。
- 统一采集关键词模板，支持 `{date}` 占位符。
- OpenClaw 搜索引擎勾选，例如百度、搜狗、头条、微信、Bing、Google、DuckDuckGo、Brave、WolframAlpha、集思录。
- 是否启用去重，以及按链接/标题/链接优先的去重策略。
- 每个来源最多采集条数。
- 自动审核最多上架条数。
- 自动审核最低重要度、最短标题长度、是否必须有新闻链接。

当前原型使用本地 JSON 文件保存审核池：

```text
services/api/data/calendar_review_store.json
```

后续生产版本建议替换为 PostgreSQL，并增加完整管理员账号、角色权限和操作日志。

## OpenClaw 多引擎搜索技能

`multi-search-engine-pro-2.0.1.zip` 是 OpenClaw 的多搜索引擎编排技能。它不直接抓取搜索结果内容，而是生成可审计的多引擎搜索入口。

当前已接入：

- 财经日历后台采集池：作为 `OpenClaw 多引擎搜索` 来源进入审核池。
- 大盘页：生成大盘、政策、资金面、收盘分析搜索入口。
- 个股页：生成公告、新闻、股吧、研报、专利等搜索入口。
- 会员财经问答页：根据问题生成多搜索引擎核验入口。

通用接口：

```text
GET /api/search/calendar?date=2026-06-15
GET /api/search/market?keyword=A股 大盘 收盘分析
GET /api/search/stock?stock=600519
GET /api/search/question?q=A股红利还能追吗
GET /api/search/links?q=任意关键词&engines=baidu,sogou,wechat,bing-cn
```

它适合做人机协同的信息入口和交叉验证来源；自动化摘要、筛选和上架仍优先使用 Tavily、百度 AI Search、公告源等可返回结构化结果的接口。

## OpenClaw Agent 对接

推荐方式：网站后端作为统一调度中心，OpenClaw Agent 作为可替换的分析执行器。

启用 OpenClaw：

```powershell
$env:ANALYSIS_PROVIDER='openclaw'
$env:OPENCLAW_ENDPOINT='http://127.0.0.1:9000/run'
$env:OPENCLAW_API_KEY='可选'
$env:OPENCLAW_TIMEOUT_SECONDS='90'
```

报告任务名和问答任务名可配置：

```powershell
$env:OPENCLAW_REPORT_TASK='stock_analysis_report'
$env:OPENCLAW_QUESTION_TASK='financial_question_answer'
```

后端会向 OpenClaw POST 统一任务包：

```json
{
  "task": "stock_analysis_report",
  "input": {
    "request": {},
    "market_snapshot": {},
    "intelligence": {}
  },
  "tools": ["multi-search-engine", "market-data", "announcement-search", "news-search"],
  "output_schema": {
    "summary": "string",
    "sections": [{"title": "string", "body": "string"}],
    "risk_factors": ["string"],
    "personalized_analysis": "string|null"
  }
}
```

OpenClaw 可以直接返回上述 JSON，也可以包在 `data` / `result` / `output` / `response` 字段里。网站后端会解包、做合规审查，再返回给前台。

管理员可测试连通性：

```text
GET /api/admin/openclaw/status
后台接口默认使用管理员登录后的 HTTP-only 会话 Cookie。仅在本地显式设置 `ADMIN_LEGACY_TOKEN` 时，运维脚本才可通过 `X-Admin-Token` 调用后台接口。
```

如果 OpenClaw 暂时不可用，报告和问答会自动回退到本地 mock provider，避免前台功能中断。

## 核心 API

- `GET /api/stocks/search?q=600519`
- `GET /api/stocks/600519/snapshot`
- `GET /api/intelligence/600519`
- `GET /api/quota`
- `POST /api/reports`
- `POST /api/questions`
- `POST /api/subscriptions`

## 推荐下一步

1. 接入真实 A 股行情源：优先 `AkShare` + `Tushare Pro`。
2. 接入公告源：巨潮资讯、上交所、深交所。
3. 接入搜索源：Tavily、百度搜索 API。
4. 接入专利和舆情源：国家知识产权局、东方财富股吧、雪球等。
5. 替换 `MockAnalysisProvider`：接入 OpenClaw、OpenAI Agent 或自研 LangGraph Agent。
6. 增加 PostgreSQL/Redis 持久化：用户、额度、订单、报告历史、证据包。
7. 接入 Web 支付：微信 H5/支付宝。
8. 复用同一套 API 开发微信小程序。
