"""标签翻译工具"""
import logging

logger = logging.getLogger(__name__)

TAG_TRANSLATIONS = {
    # 盈利能力
    "Steady Profit": "持续盈利",
    "High Profit": "高收益",
    "Profit": "盈利",
    "Top Performer": "头部交易员",

    # 资金规模
    "Large Capital": "大资金",
    "Medium Capital": "中等资金",
    "Small Capital": "小资金",

    # 交易方向偏好
    "Direction Neutral": "双向持仓",
    "Long Bias": "多头偏好",
    "Short Bias": "空头偏好",

    # 持仓周期
    "Ultra Short Term": "超短线",
    "Short Term": "短线",
    "Medium Term": "中线",
    "Long Term": "长线",

    # 交易风格
    "Conservative Long Term": "稳健长线",
    "Conservative Short Term": "稳健短线",
    "Aggressive Short Term": "激进短线",
    "Aggressive": "激进风格",
    "Conservative": "稳健风格",
    "Sharp Shooter": "狙击手",
    "Trend Follower": "趋势交易者",
    "Newbie": "新手",
    "Scalper": "剥头皮",
    "Steady Winner": "稳健赢家",

    # 风险等级
    "High Risk High Return": "高风险高回报",
    "Low Risk": "低风险",
    "Losing Trader": "亏损交易者",
    "High Risk": "高风险型",

    # 其他标签（兼容旧格式）
    "swing_trader": "波段交易",
    "day_trader": "日内交易",
    "scalper": "高频剥头皮",
    "high_leverage": "高杠杆",
    "low_leverage": "低杠杆",
    "kol": "KOL",
    "vc": "VC",
    "Volatility Arbitrage": "波动套利",
    "Low Frequency High Precision": "低频高精度",
}


def translate_tag(tag_en: str) -> str:
    """将英文标签翻译成中文"""
    if not tag_en or not isinstance(tag_en, str):
        return tag_en

    return TAG_TRANSLATIONS.get(tag_en, tag_en)


def translate_tags(tags_en: list) -> list:
    """批量翻译标签"""
    return [translate_tag(tag) for tag in tags_en]
