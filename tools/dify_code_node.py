"""Dify「代码执行 / 代码节点」用的备用实现（B 方案）。

什么时候用：cloudflared / ngrok 隧道起不来，Dify 云端调不到本地工具服务时，
把这段贴进 Chatflow 的代码节点，用它承担日期与金额计算。

用法（Chatflow 里）：
    开始 → LLM 判断类型 → 条件分支
        ├─ 日期类 → 代码节点(op="due_date")      → LLM 汇总 → 回复
        ├─ 金额类 → 代码节点(op="amounts")       → LLM 汇总 → 回复
        └─ 其他   → LLM（知识库）→ 回复

    代码节点输入变量：
        op           字符串，due_date 或 amounts
        payload_json 字符串，参数 JSON：
                     due_date → {"start_date":"2025-03-10","duration_days":120,"include_start_day":true,"extension_days":18}
                     amounts  → {"total_amount":1860000,"items":[{"name":"预付款","ratio_percent":30}]}

注意：这段是 tools/doc_tools.py 的复制版，因为 Dify 代码沙箱无法 import 本仓库模块。
     改动请两边同步，并以 doc_tools.py 为准（那边有 19 项自测）。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日", "%Y.%m.%d")
WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _parse_date(value: str) -> date:
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"无法识别的日期：{value!r}")


def _cn(d: date) -> str:
    return f"{d.year} 年 {d.month} 月 {d.day} 日"


def _due_date(args: dict) -> dict:
    duration = int(args["duration_days"])
    extension = int(args.get("extension_days") or 0)
    include_start = bool(args.get("include_start_day", True))
    if duration <= 0:
        raise ValueError("工期天数必须为正整数")

    start = _parse_date(args["start_date"])
    offset = duration - 1 if include_start else duration
    base_due = start + timedelta(days=offset)
    final_due = base_due + timedelta(days=extension)
    return {
        "base_due_date": base_due.isoformat(),
        "due_date": final_due.isoformat(),
        "due_date_cn": _cn(final_due),
        "weekday": WEEKDAY_CN[final_due.weekday()],
        "conclusion": f"最终交付日为{_cn(final_due)}（{final_due.isoformat()}）",
    }


def _amounts(args: dict) -> dict:
    total = round(float(args["total_amount"]), 2)
    if total <= 0:
        raise ValueError("合同总价必须大于 0")

    rows, ratio_sum = [], 0.0
    for item in args.get("items") or []:
        name = item.get("name") or "未命名款项"
        if item.get("amount") is not None:
            amount = round(float(item["amount"]), 2)
            ratio = round(amount / total * 100, 4)
        else:
            ratio = float(str(item["ratio_percent"]).replace("%", ""))
            amount = round(total * ratio / 100, 2)
        ratio_sum += ratio
        rows.append({"name": name, "amount": amount, "amount_cn": f"{amount:,.2f}", "ratio_percent": ratio})

    s = round(sum(r["amount"] for r in rows), 2)
    diff = round(total - s, 2)
    return {
        "items": rows,
        "sum_amount": s,
        "diff": diff,
        "balanced": abs(diff) < 0.01,
        "ratio_sum_percent": round(ratio_sum, 4),
        "conclusion": (
            f"各笔合计 {s:,.2f} 元，与合同总价 {total:,.2f} 元一致"
            if abs(diff) < 0.01
            else f"各笔合计 {s:,.2f} 元，与合同总价 {total:,.2f} 元相差 {diff:,.2f} 元"
        ),
    }


def main(inputs: dict) -> dict:
    """Dify 代码节点入口：入参是输入变量 dict，返回 dict。"""
    op = (inputs.get("op") or "").strip()
    raw = inputs.get("payload_json") or "{}"
    try:
        args = json.loads(raw) if isinstance(raw, str) else dict(raw)
        if op == "due_date":
            result = {"ok": True, **_due_date(args)}
        elif op == "amounts":
            result = {"ok": True, **_amounts(args)}
        else:
            result = {"ok": False, "error": f"未知 op：{op!r}，应为 due_date 或 amounts"}
    except (ValueError, TypeError, KeyError) as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"result": json.dumps(result, ensure_ascii=False)}


if __name__ == "__main__":
    # 本地自测：python tools/dify_code_node.py
    print(main({"op": "due_date", "payload_json": '{"start_date":"2025-03-10","duration_days":120,"extension_days":18}'})["result"])
    print(
        main(
            {
                "op": "amounts",
                "payload_json": '{"total_amount":1860000,"items":[{"name":"预付款","ratio_percent":30},{"name":"质保金","ratio_percent":5}]}',
            }
        )["result"]
    )
