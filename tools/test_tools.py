"""工具函数自测：不依赖 Dify、不依赖网络，`python tools/test_tools.py` 直接跑。

这里的期望值全部来自 corpus/src 里的语料，改语料就要同步改这里——
这也是「答案可核对」的一部分：题目、语料、工具三者必须对得上。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from doc_tools import calc_due_date, summarize_amounts  # noqa: E402

PASS = 0


def check(name: str, got, want) -> None:
    global PASS
    ok = got == want
    if ok:
        PASS += 1
        print(f"[ok] {name}")
    else:
        print(f"[FAIL] {name}: got={got!r} want={want!r}")
        raise SystemExit(1)


def test_due_date() -> None:
    # 合同 3.1/3.2：开工 2025-03-10，工期 120 个日历日，含起算日
    r = calc_due_date("2025-03-10", 120, True, 0)
    check("原定交付日", r["due_date"], "2025-07-07")
    check("原定交付日（中文）", r["due_date_cn"], "2025 年 7 月 7 日")

    # 合同 8.2：顺延 18 个日历日
    r2 = calc_due_date("2025-03-10", 120, True, 18)
    check("顺延后交付日", r2["due_date"], "2025-07-25")

    # 起算日不计入时应晚一天
    r3 = calc_due_date("2025-03-10", 120, False, 0)
    check("起算日不计入", r3["due_date"], "2025-07-08")

    # 中文日期格式也要能解析
    r4 = calc_due_date("2025年3月10日", 120, True, 0)
    check("中文日期入参", r4["due_date"], "2025-07-07")

    # 跨年
    r5 = calc_due_date("2025-12-20", 30, True, 0)
    check("跨年交付日", r5["due_date"], "2026-01-18")


def test_amounts() -> None:
    # 合同 2.1 + 第四条：30 / 40 / 25 / 5
    r = summarize_amounts(
        1860000,
        [
            {"name": "预付款", "ratio_percent": 30},
            {"name": "交付款", "ratio_percent": 40},
            {"name": "验收款", "ratio_percent": 25},
            {"name": "质保金", "ratio_percent": 5},
        ],
    )
    check("预付款金额", r["items"][0]["amount"], 558000.0)
    check("交付款金额", r["items"][1]["amount"], 744000.0)
    check("验收款金额", r["items"][2]["amount"], 465000.0)
    check("质保金金额", r["items"][3]["amount"], 93000.0)
    check("合计", r["sum_amount"], 1860000.0)
    check("是否一致", r["balanced"], True)

    # 直接给金额也能算比例
    r2 = summarize_amounts(1860000, [{"name": "质保金", "amount": 93000}])
    check("由金额反算比例", r2["items"][0]["ratio_percent"], 5.0)

    # 故意写错一个数，应判定不一致
    r3 = summarize_amounts(
        1860000,
        [{"name": "预付款", "ratio_percent": 30}, {"name": "其他", "ratio_percent": 60}],
    )
    check("故意缺 10% 时不一致", r3["balanced"], False)
    check("差额", r3["diff"], 186000.0)


def test_errors() -> None:
    for fn, kwargs, tag in [
        (calc_due_date, {"start_date": "2025-03-10", "duration_days": 0}, "工期为 0"),
        (calc_due_date, {"start_date": "03/10/2025", "duration_days": 120}, "日期格式错"),
        (summarize_amounts, {"total_amount": 0, "items": []}, "总价为 0"),
        (summarize_amounts, {"total_amount": 100, "items": [{"name": "x"}]}, "款项无金额"),
    ]:
        try:
            fn(**kwargs)
        except (ValueError, TypeError):
            global PASS
            PASS += 1
            print(f"[ok] 报错检查：{tag}")
        else:
            print(f"[FAIL] 应该报错：{tag}")
            raise SystemExit(1)


if __name__ == "__main__":
    test_due_date()
    test_amounts()
    test_errors()
    print(f"\n全部通过：{PASS} 项")
