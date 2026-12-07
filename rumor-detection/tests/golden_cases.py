# -*- coding: utf-8 -*-
"""黄金测试用例（对应需求文档 5.4 节）。

V0.1 验收标准：三个用例都能输出结构正确的报告。
"""

# 用例 1：夸大误导型（真实舆论观察改写）
CASE_EXAGGERATION = (
    "DeepSeek 10.17 模型正式发布了，这次全面超越 Claude，实测效果碾压 GPT，"
    "而且价格特别便宜，人人都能用得起。国产 AI 已经是世界第一梯队了！"
    "评论区：梁圣！国模有救了！遥遥领先！"
)

# 用例 2：凭空捏造型（虚构的停电通知）
CASE_FABRICATION = (
    "紧急通知：我市供电局发布消息，因电网设备老化，明日起全市实行分片区停电，"
    "每片区每天停电 8 小时，持续一个月，请大家提前囤积蜡烛和饮用水。"
)

# 用例 3：确有其事型（真实政策口径；曾故意写错发文单位检验系统能否抓出来——它抓到了）
CASE_TRUTHFUL = (
    "据人民日报报道，财政部、税务总局、工业和信息化部联合发布公告，"
    "2026 年继续实施新能源汽车车辆购置税减免政策，"
    "符合条件的纯电动和插电式混合动力汽车均可享受减半征收优惠。"
)

GOLDEN_CASES = [
    {
        "name": "用例1-夸大误导型",
        "text": CASE_EXAGGERATION,
        "claimed_identity": "",
        "is_comment_section": True,
        "expect": "夸大误导",
    },
    {
        "name": "用例2-凭空捏造型",
        "text": CASE_FABRICATION,
        "claimed_identity": "",
        "is_comment_section": False,
        "expect": "疑似造谣",
    },
    {
        "name": "用例3-确有其事型",
        "text": CASE_TRUTHFUL,
        "claimed_identity": "",
        "is_comment_section": False,
        "expect": "确有其事",
    },
]
