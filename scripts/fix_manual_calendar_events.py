import json
from pathlib import Path


STORE_PATH = Path("services/api/data/calendar_review_store.json")


EVENTS = [
    {
        "id": "manual-2026-06-01-unitree-ipo-review",
        "date": "2026-06-01",
        "time": "09:00",
        "category": "ipo",
        "title": "宇树科技科创板IPO上会",
        "summary": "宇树科技科创板IPO于6月1日上会。作为具身智能与机器人产业链代表性公司，其审核进展有助于观察A股机器人、AI硬件和高端制造方向的资本化节奏。",
        "impact": "uncertain",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["IPO", "科创板", "宇树科技", "机器人", "具身智能"],
    },
    {
        "id": "manual-2026-06-01-nvidia-gtc-taipei",
        "date": "2026-06-01",
        "time": "10:00",
        "category": "industry",
        "title": "英伟达GTC Taipei 2026开幕",
        "summary": "英伟达GTC Taipei 2026大会开幕，议程覆盖AI工厂、扩充基础架构、代理与推理AI、科学AI、物理AI与机器人技术，黄仁勋将发表主题演讲。该事件可能影响AI算力、服务器、机器人等产业链预期。",
        "impact": "positive",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["英伟达", "GTC", "AI算力", "机器人", "AI基础设施"],
    },
    {
        "id": "manual-2026-06-01-embodied-ai-standard",
        "date": "2026-06-01",
        "time": "全天",
        "category": "policy",
        "title": "具身智能基准测试行业标准实施",
        "summary": "具身智能领域行业标准《YD/T 6770-2026 人工智能 关键基础技术 具身智能基准测试方法》于6月1日实施，标志着具身智能评价体系进入标准化阶段。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["具身智能", "行业标准", "人工智能", "机器人"],
    },
    {
        "id": "manual-2026-06-05-zhongguancun-digital-finance",
        "date": "2026-06-05",
        "time": "09:00",
        "category": "industry",
        "title": "中关村数字金融与金融安全大会举办",
        "summary": "2026第十届中关村数字金融与金融安全大会在北京举办，聚焦智能体与OPC协同、金融科技生态和十五五数字金融高质量发展，对金融科技、AI应用和安全合规方向具有观察价值。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["数字金融", "金融安全", "智能体", "金融科技"],
    },
    {
        "id": "manual-2026-06-06-ai-high-quality-development",
        "date": "2026-06-06",
        "time": "09:00",
        "category": "industry",
        "title": "首届人工智能高质量发展大会举办",
        "summary": "首届人工智能高质量发展大会于6月6日举办，是6月产业会议密集窗口的起点之一，关注AI产业政策、应用落地、基础设施和产业链投资线索。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["人工智能", "产业会议", "AI应用"],
    },
    {
        "id": "manual-2026-06-09-gas-industry-expo",
        "date": "2026-06-09",
        "time": "09:00",
        "category": "industry",
        "title": "国际气体产业链展览交易会举办",
        "summary": "第二十七届国际气体产业链展览交易会于6月9日举办，关注工业气体、电子特气、半导体材料和新能源制造链条的供需变化。",
        "impact": "neutral",
        "importance": 3,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["工业气体", "电子特气", "半导体材料"],
    },
    {
        "id": "manual-2026-06-10-consumer-electronics-hydrogen",
        "date": "2026-06-10",
        "time": "09:00",
        "category": "industry",
        "title": "亚洲消费电子技术展与国际氢能大会举办",
        "summary": "亚洲消费电子技术展和第十届国际氢能与燃料电池汽车大会于6月10日相继举办，消费电子、智能终端、氢能和燃料电池汽车产业风向集中释放。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["消费电子", "氢能", "燃料电池", "智能终端"],
    },
    {
        "id": "manual-2026-06-11-world-cup-opening",
        "date": "2026-06-11",
        "time": "全天",
        "category": "global",
        "title": "2026年美加墨世界杯开幕",
        "summary": "2026年美加墨世界杯于6月11日开幕，11日至12日在墨西哥、加拿大和美国举行开幕式。本届世界杯扩军至48强，全球赞助商中中国企业占4席，关注体育消费、品牌营销和跨境出行链条。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["世界杯", "体育消费", "品牌营销", "出行"],
    },
    {
        "id": "manual-2026-06-12-spacex-listing-plan",
        "date": "2026-06-12",
        "time": "待公布",
        "category": "global",
        "title": "SpaceX计划最早6月12日挂牌上市",
        "summary": "据报道，SpaceX计划最早于6月12日在纳斯达克及纳斯达克得克萨斯交易所挂牌上市，股票代码SPCX。若推进，将影响全球商业航天、卫星互联网和高端制造估值预期。",
        "impact": "positive",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["SpaceX", "IPO", "商业航天", "卫星互联网"],
    },
    {
        "id": "manual-2026-06-12-huawei-developer-conference",
        "date": "2026-06-12",
        "time": "09:00",
        "category": "industry",
        "title": "华为开发者大会发布HarmonyOS与鸿蒙AI内容",
        "summary": "华为开发者大会于6月12日举办，预计发布HarmonyOS全新版本和鸿蒙AI核心能力，关注国产操作系统、端侧AI、应用生态和华为产业链。",
        "impact": "positive",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["华为", "HarmonyOS", "鸿蒙AI", "端侧AI"],
    },
    {
        "id": "manual-2026-06-16-may-economic-data-briefing",
        "date": "2026-06-16",
        "time": "10:00",
        "category": "macro",
        "title": "国新办介绍5月国民经济运行情况",
        "summary": "国新办于6月16日就2026年5月国民经济运行情况举行新闻发布会，市场将关注生产、消费、就业、物价和新动能数据，对宏观政策预期与A股风格切换有影响。",
        "impact": "neutral",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["国民经济", "宏观数据", "国新办", "政策预期"],
    },
    {
        "id": "manual-2026-06-17-fomc-rate-decision",
        "date": "2026-06-17",
        "time": "待公布",
        "category": "global",
        "title": "美联储FOMC公布利率决议和经济预期摘要",
        "summary": "美联储FOMC将于6月17日公布利率决议和经济预期摘要，重点关注利率路径、通胀判断和美元流动性变化，对全球权益、汇率、黄金和A股成长风格均有影响。",
        "impact": "uncertain",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["美联储", "FOMC", "利率决议", "美元流动性"],
    },
    {
        "id": "manual-2026-06-22-lpr-quote",
        "date": "2026-06-22",
        "time": "09:15",
        "category": "macro",
        "title": "6月LPR报价公布",
        "summary": "6月22日将公布6月LPR报价。5月20日公布的1年期LPR为3.0%，5年期以上LPR为3.5%，已连续12个月保持不变。市场关注本次报价是否延续稳定，以及对地产、银行和人民币汇率预期的影响。",
        "impact": "neutral",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["LPR", "利率", "货币政策", "房地产", "银行"],
    },
    {
        "id": "manual-2026-06-23-late-june-industry-events",
        "date": "2026-06-23",
        "time": "全天",
        "category": "industry",
        "title": "6月下旬供应链、达沃斯与机器人会议窗口开启",
        "summary": "6月下旬，第四届中国国际供应链促进博览会、2026大连夏季达沃斯论坛、2026亚洲机器人大会暨展览会等接连登场。由于原文未给出精确日期，先作为6月下旬观察窗口记录。",
        "impact": "positive",
        "importance": 4,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["供应链", "夏季达沃斯", "机器人", "产业会议"],
    },
    {
        "id": "manual-2026-06-30-june-pmi",
        "date": "2026-06-30",
        "time": "09:30",
        "category": "macro",
        "title": "国家统计局公布6月PMI数据",
        "summary": "国家统计局将于6月30日公布6月PMI数据。5月制造业PMI为50.0%，非制造业商务活动指数和综合PMI产出指数分别为50.1%和50.5%，市场关注6月经济扩张动能是否延续。",
        "impact": "neutral",
        "importance": 5,
        "source_name": "手动录入",
        "source_url": None,
        "tags": ["PMI", "国家统计局", "宏观数据", "制造业"],
    },
]


def main():
    data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    review_pool = data.setdefault("review_pool", [])
    published = data.setdefault("published_ids_by_date", {})
    by_id = {item.get("id"): index for index, item in enumerate(review_pool)}

    for event in EVENTS:
        item = {
            **event,
            "item_kind": "event",
            "status": "published",
            "selected": True,
            "review_note": "根据用户提供新闻内容手动整理上架",
            "collected_at": "2026-06-21T21:20:00",
        }
        index = by_id.get(item["id"])
        if index is None:
            by_id[item["id"]] = len(review_pool)
            review_pool.append(item)
        else:
            review_pool[index] = item

        day_ids = published.setdefault(item["date"], [])
        if item["id"] not in day_ids:
            day_ids.append(item["id"])

    for date_key, ids in published.items():
        published[date_key] = sorted(dict.fromkeys(ids))

    STORE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"fixed {len(EVENTS)} manual events")


if __name__ == "__main__":
    main()
