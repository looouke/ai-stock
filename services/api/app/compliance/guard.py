DISCLAIMER = (
    "免责声明：本报告由 AI 基于公开信息和第三方数据自动生成，仅用于信息整理和学习参考，"
    "不构成任何投资建议、收益承诺或交易依据。证券市场有风险，投资需谨慎。"
    "用户应结合自身风险承受能力独立判断，并自行承担投资风险。"
)

BLOCKED_PHRASES = [
    "保证收益",
    "必然上涨",
    "一定上涨",
    "推荐买入",
    "推荐卖出",
    "立即买入",
    "立即卖出",
    "必须买入",
    "必须卖出",
    "止损价",
    "目标收益",
    "收益预测",
    "满仓",
    "清仓",
]


def review_text(parts: list[str]) -> tuple[str, list[str]]:
    joined = "\n".join(parts)
    hits = [phrase for phrase in BLOCKED_PHRASES if phrase in joined]
    return ("needs_review" if hits else "approved", hits)


def soften_compliance_risk(text: str) -> str:
    replacements = {
        "推荐买入": "可作为后续观察线索",
        "推荐卖出": "需重新评估风险暴露",
        "立即买入": "可关注后续条件是否确认",
        "立即卖出": "需要重新评估风险暴露",
        "必须买入": "可作为后续观察线索",
        "必须卖出": "需重新审视集中度风险",
        "止损价": "风险观察位置",
        "目标收益": "情景观察结果",
        "收益预测": "不确定性情景分析",
        "保证收益": "不存在收益保证",
        "必然上涨": "存在上涨或下跌等多种可能",
        "一定上涨": "未来走势存在不确定性",
        "满仓": "提高仓位前需谨慎评估风险承受能力",
        "清仓": "降低仓位前需结合自身情况独立判断",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text
