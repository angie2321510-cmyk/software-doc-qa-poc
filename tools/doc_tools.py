"""文档问答智能体的两个工具函数（纯函数，无外部依赖，可单独测试）。

设计原则：模型只负责「判断要不要调」和「转述结果」，算术一律交给代码。
这两个函数既被 tools/server.py 包成 HTTP 接口给 Dify 自定义工具用，
也可以在本地直接 import 做单元测试。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日", "%Y.%m.%d")

WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _parse_date(value: str) -> date:
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"无法识别的日期：{value!r}，请使用 2025-03-10 这样的格式")


def _cn(d: date) -> str:
    return f"{d.year} 年 {d.month} 月 {d.day} 日"


def calc_due_date(
    start_date: str,
    duration_days: int,
    include_start_day: bool = True,
    extension_days: int = 0,
) -> dict[str, Any]:
    """按「开工日 + 工期」推算交付日。

    Args:
        start_date: 开工日，如 2025-03-10。
        duration_days: 工期天数（日历日），必须为正整数。
        include_start_day: 起算日是否计入工期。合同写「含起算日」时为 True。
        extension_days: 顺延天数，可为 0。

    Returns:
        含 due_date（YYYY-MM-DD）、due_date_cn、weekday、used_days 等字段。
    """
    if not isinstance(duration_days, int) or duration_days <= 0:
        raise ValueError(f"工期天数必须是正整数，收到 {duration_days!r}")
    if not isinstance(extension_days, int) or extension_days < 0:
        raise ValueError(f"顺延天数必须是非负整数，收到 {extension_days!r}")

    start = _parse_date(start_date)
    offset = duration_days - 1 if include_start_day else duration_days
    base_due = start + timedelta(days=offset)
    final_due = base_due + timedelta(days=extension_days)

    return {
        "start_date": start.isoformat(),
        "duration_days": duration_days,
        "include_start_day": include_start_day,
        "extension_days": extension_days,
        "base_due_date": base_due.isoformat(),
        "base_due_date_cn": _cn(base_due),
        "due_date": final_due.isoformat(),
        "due_date_cn": _cn(final_due),
        "weekday": WEEKDAY_CN[final_due.weekday()],
        "total_calendar_days": offset + extension_days + 1,
    }


def _to_amount(item: dict[str, Any], total: float) -> tuple[float | None, float | None]:
    """返回 (amount, ratio_percent)。两者至少有一个能算出来。"""
    amount = item.get("amount")
    ratio = item.get("ratio_percent", item.get("ratio"))

    if amount is not None and str(amount).strip() != "":
        return round(float(amount), 2), (round(float(amount) / total * 100, 4) if total else None)

    if ratio is not None and str(ratio).strip() != "":
        r = float(str(ratio).replace("%", "").strip())
        return round(total * r / 100, 2), round(r, 4)

    return None, None


def summarize_amounts(total_amount: float, items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """按比例拆分合同款，并校验各笔金额之和是否等于合同总价。

    Args:
        total_amount: 合同总价（元）。
        items: 款项列表，每项形如
            {"name": "预付款", "ratio_percent": 30}
            或 {"name": "质保金", "amount": 93000}。
            ratio_percent 用百分数（30 表示 30%），不要用 0.3。

    Returns:
        含 items（每笔金额）、sum_amount、diff、balanced、ratio_sum_percent 等字段。
    """
    total = round(float(total_amount), 2)
    if total <= 0:
        raise ValueError(f"合同总价必须大于 0，收到 {total_amount!r}")

    rows: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise ValueError(f"items 的每一项都必须是对象，收到 {raw!r}")
        name = str(raw.get("name") or "未命名款项")
        amount, ratio = _to_amount(raw, total)
        if amount is None:
            raise ValueError(f"款项「{name}」既没有 amount 也没有 ratio_percent，无法计算")
        rows.append(
            {
                "name": name,
                "amount": amount,
                "amount_cn": f"{amount:,.2f}",
                "ratio_percent": ratio,
            }
        )

    s = round(sum(r["amount"] for r in rows), 2)
    ratio_sum = round(sum(r["ratio_percent"] or 0 for r in rows), 4)
    diff = round(total - s, 2)

    return {
        "total_amount": total,
        "items": rows,
        "sum_amount": s,
        "diff": diff,
        "balanced": abs(diff) < 0.01,
        "ratio_sum_percent": ratio_sum,
        "ratio_balanced": abs(ratio_sum - 100) < 0.01,
        "conclusion": (
            f"各笔合计 {s:,.2f} 元，与合同总价 {total:,.2f} 元一致"
            if abs(diff) < 0.01
            else f"各笔合计 {s:,.2f} 元，与合同总价 {total:,.2f} 元相差 {diff:,.2f} 元"
        ),
    }
