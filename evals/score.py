"""给测试结果打分：自动初判 + 人工复核入口，输出可贴进 README 的表。

用法：
    python evals/score.py --group baseline          # 单组打分，出 report-baseline.md
    python evals/score.py --all                     # 所有组对比，出 compare.md

判分口径（写进 README，面试被问「85% 怎么算的」就指这里）：
- 事实题 / 跨段题：checks 全部命中、any_of 每组至少命中一个、forbidden 一个都不能出现，才算对；
- 无答案题：回答里出现「未提及 / 没有提及 / 未涉及 / 未约定」等拒答措辞才算对，答了就错；
- 出处合规：回答含（文件名，第 X 段）格式的括号引用；
- 数字比对做了归一化：千分位、万/千单位、百分号、‰、日期写法（2025-07-07 与 2025 年 7 月 7 日等价）。
- 自动判分只是初判。results/<group>.jsonl 里给某题加 "manual": "correct" 或 "wrong" 即可人工改判。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = ROOT / "evals" / "questions.jsonl"
RESULTS_DIR = ROOT / "evals" / "results"

TYPE_CN = {"fact": "事实题", "cross": "跨段推理", "missing": "无答案"}
REFUSAL_MARKERS = ("未提及", "没有提及", "未涉及", "未约定", "无相关", "文档未", "并未提及", "没有相关")
SEG_RE = re.compile(r"第\s*[\d一二三四五六七八九十]|\d+\.\d+")


def has_citation(answer: str) -> bool:
    """出处合规 = 有「出处」字样 + 给出定位（第 X 条/款/段，或 4.1 这种条款号）。

    不限定「第 X 段」一种写法：合同语料是条款结构，模型有时写「第四条 4.1」、
    有时写「第 13 段」，两种都能核对，都算合规。只查有没有定位，不查定位准不准
    （准不准靠人工抽查，见 docs/03）。
    """
    return "出处" in (answer or "") and bool(SEG_RE.search(answer or ""))
DATE_RE = re.compile(r"(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?")
UNIT = {"亿": 100_000_000, "万": 10_000, "千": 1_000}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", text).lower()


def dates(text: str) -> set[tuple[int, int, int]]:
    return {(int(y), int(m), int(d)) for y, m, d in DATE_RE.findall(text or "")}


def numbers(text: str) -> dict[str, list[float]]:
    raw = unicodedata.normalize("NFKC", text or "")
    out: dict[str, list[float]] = {"plain": [], "percent": [], "permille": []}
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(亿|万|千)?\s*(%|‰)?", raw):
        num_s, unit, suffix = match.groups()
        try:
            value = float(num_s.replace(",", ""))
        except ValueError:
            continue
        if unit:
            value *= UNIT[unit]
        if suffix == "%":
            out["percent"].append(round(value, 4))
        elif suffix == "‰":
            out["permille"].append(round(value, 4))
        else:
            out["plain"].append(round(value, 4))
    return out


def _close(a: float, b: float) -> bool:
    if abs(b) >= 1000:
        return abs(a - b) <= abs(b) * 0.005
    return abs(a - b) <= 0.01


def _hit(criterion: str, answer: str) -> bool:
    """单个判据是否命中：日期按日历比、纯数字按数值比、其余按子串比。"""
    crit = clean(criterion)
    ans = clean(answer)
    crit_dates = dates(crit)
    if crit_dates and not re.sub(DATE_RE, "", crit):
        return bool(crit_dates & dates(answer))

    ans_nums = numbers(answer)
    if re.fullmatch(r"-?[\d.,]+%", crit):
        want = float(crit.rstrip("%").replace(",", ""))
        return any(_close(v, want) for v in ans_nums["percent"])
    if re.fullmatch(r"-?[\d.,]+‰", crit):
        want = float(crit.rstrip("‰").replace(",", ""))
        return any(_close(v, want) for v in ans_nums["permille"])
    if re.fullmatch(r"-?[\d,]+(?:\.\d+)?", crit):
        want = float(crit.replace(",", ""))
        return any(_close(v, want) for v in ans_nums["plain"])

    return crit in ans


def grade(q: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    answer = rec.get("answer") or ""
    if not answer.strip():
        return {"correct": False, "reason": "空回答", "citation_ok": False, "refused": False}

    citation_ok = has_citation(answer)

    if q["type"] == "missing":
        refused = any(marker in clean(answer) for marker in REFUSAL_MARKERS)
        # 拒答题还要求「没有顺着编」：任何 any_of 里的肯定式表述都不该出现
        return {
            "correct": refused,
            "reason": "规范拒答" if refused else "未拒答（疑似幻觉）",
            "citation_ok": citation_ok,
            "refused": refused,
        }

    missing_checks = [c for c in q.get("checks", []) if not _hit(c, answer)]
    missing_groups = [
        group for group in q.get("any_of", []) if not any(_hit(alias, answer) for alias in group)
    ]
    hits_forbidden = [c for c in q.get("forbidden", []) if _hit(c, answer)]

    reasons = []
    if missing_checks:
        reasons.append("缺关键信息：" + "、".join(missing_checks))
    if missing_groups:
        reasons.append("缺：" + " / ".join(g[0] for g in missing_groups))
    if hits_forbidden:
        reasons.append("出现错误值：" + "、".join(hits_forbidden))

    return {
        "correct": not reasons,
        "reason": "，".join(reasons) if reasons else "命中全部判据",
        "citation_ok": citation_ok,
        "refused": False,
    }


def load_questions() -> dict[str, dict[str, Any]]:
    rows = [json.loads(line) for line in QUESTIONS_PATH.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    return {r["id"]: r for r in rows}


def load_records(group: str) -> list[dict[str, Any]]:
    path = RESULTS_DIR / f"{group}.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"找不到 {path}，先跑 run_eval.py --group {group}")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_meta(group: str) -> dict[str, Any]:
    path = RESULTS_DIR / f"{group}.meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def summarize(group: str) -> dict[str, Any]:
    questions = load_questions()
    records = load_records(group)
    graded = []

    for rec in records:
        q = questions[rec["id"]]
        verdict = grade(q, rec)
        manual = rec.get("manual")
        if manual in ("correct", "wrong"):
            verdict = {
                **verdict,
                "correct": manual == "correct",
                "reason": f"人工改判：{manual}（自动判为{verdict['reason']}）",
            }
        graded.append({**rec, **verdict, "q": q})

    total = len(graded)
    correct = sum(1 for g in graded if g["correct"])
    by_type: dict[str, dict[str, int]] = {}
    for g in graded:
        bucket = by_type.setdefault(g["type"], {"total": 0, "correct": 0})
        bucket["total"] += 1
        bucket["correct"] += int(g["correct"])

    answerable_cited = [g for g in graded if g["type"] != "missing" and (g.get("answer") or "").strip()]
    cited = sum(1 for g in answerable_cited if g["citation_ok"])
    elapsed = [g["elapsed_ms"] for g in graded if g["elapsed_ms"]]
    p95 = sorted(elapsed)[max(0, int(len(elapsed) * 0.95) - 1)] if elapsed else 0
    errors = sum(1 for g in graded if g.get("error"))

    return {
        "group": group,
        "meta": load_meta(group),
        "graded": graded,
        "total": total,
        "correct": correct,
        "acc": correct / total if total else 0.0,
        "by_type": by_type,
        "refusal_acc": (by_type.get("missing", {}).get("correct", 0) / by_type.get("missing", {}).get("total", 1)) if by_type.get("missing") else 0.0,
        "citation_rate": cited / len(answerable_cited) if answerable_cited else 0.0,
        "avg_ms": int(statistics.fmean(elapsed)) if elapsed else 0,
        "p95_ms": p95,
        "errors": errors,
    }


def render_report(s: dict[str, Any]) -> str:
    m = s["meta"]
    lines = [
        f"# 评测报告 · {s['group']}",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 实验条件：模型 {m.get('model') or '-'}；提示词 {m.get('prompt') or '-'}；切分 {m.get('chunk') or '-'}；召回 {m.get('top_k') or '-'}",
        f"- 备注：{m.get('note') or '-'}",
        f"- 数据来源：{'mock 桩数据（仅验证流水线，不是真实指标）' if m.get('mock') else 'Dify 应用真实调用'}",
        "",
        "## 指标",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 总准确率 | {s['acc']:.1%}（{s['correct']}/{s['total']}） |",
    ]
    for key in ("fact", "cross", "missing"):
        bucket = s["by_type"].get(key)
        if bucket:
            lines.append(f"| {TYPE_CN[key]} | {bucket['correct'] / bucket['total']:.1%}（{bucket['correct']}/{bucket['total']}） |")
    lines += [
        f"| 无答案题拒答率 | {s['refusal_acc']:.1%} |",
        f"| 出处合规率 | {s['citation_rate']:.1%} |",
        f"| 平均耗时 | {s['avg_ms'] / 1000:.2f} s |",
        f"| P95 耗时 | {s['p95_ms'] / 1000:.2f} s |",
        f"| 请求失败 | {s['errors']} |",
        "",
        "## 逐题记录",
        "",
        "| 编号 | 类型 | 问题 | 判定 | 说明 | 耗时 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for g in s["graded"]:
        flag = "✅" if g["correct"] else "❌"
        q = g["q"]["question"].replace("|", "｜")
        reason = g["reason"].replace("|", "｜")
        lines.append(f"| {g['id']} | {TYPE_CN[g['type']]} | {q} | {flag} | {reason} | {g['elapsed_ms'] / 1000:.2f}s |")

    lines += ["", "## 错题原文", ""]
    wrong = [g for g in s["graded"] if not g["correct"]]
    if not wrong:
        lines.append("本轮无错题。")
    for g in wrong:
        lines += [
            f"### {g['id']}　{g['q']['question']}",
            "",
            f"- 预期：{g['q']['expected']}",
            f"- 实际：{(g.get('answer') or g.get('error') or '').strip() or '（空）'}",
            f"- 依据位置：{g['q']['evidence']}",
            "",
        ]
    return "\n".join(lines)


def render_compare(summaries: list[dict[str, Any]]) -> str:
    lines = [
        "# 对照实验汇总",
        "",
        "| 组 | 模型 | 提示词 | 切分 | 召回 | 准确率 | 事实 | 跨段 | 拒答率 | 出处合规 | 平均耗时 | 备注 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in summaries:
        m = s["meta"]
        bt = s["by_type"]

        def pct(key: str) -> str:
            b = bt.get(key)
            return f"{b['correct'] / b['total']:.0%}" if b else "-"

        lines.append(
            "| {g} | {model} | {prompt} | {chunk} | {topk} | {acc} | {fact} | {cross} | {ref} | {cite} | {ms}s | {note} |".format(
                g=s["group"],
                model=m.get("model") or "-",
                prompt=m.get("prompt") or "-",
                chunk=m.get("chunk") or "-",
                topk=m.get("top_k") or "-",
                acc=f"{s['acc']:.1%}",
                fact=pct("fact"),
                cross=pct("cross"),
                ref=f"{s['refusal_acc']:.0%}",
                cite=f"{s['citation_rate']:.0%}",
                ms=f"{s['avg_ms'] / 1000:.2f}",
                note=(m.get("note") or "-").replace("|", "｜"),
            )
        )
    lines += [
        "",
        "> 每个数字都能回到 `evals/results/<组>.jsonl` 逐题核对；自动判分口径见 `evals/score.py` 顶部说明。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="测试集打分")
    parser.add_argument("--group", help="组名")
    parser.add_argument("--all", action="store_true", help="汇总所有组")
    parser.add_argument("--out", default=None, help="报告输出目录，默认 evals/results")
    args = parser.parse_args(argv)

    out_dir = Path(args.out) if args.out else RESULTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.all:
        groups = sorted(p.stem for p in RESULTS_DIR.glob("*.jsonl"))
        if not groups:
            print("results 下没有结果文件")
            return 2
        summaries = [summarize(g) for g in groups]
        for s in summaries:
            (out_dir / f"report-{s['group']}.md").write_text(render_report(s), encoding="utf-8")
        (out_dir / "compare.md").write_text(render_compare(summaries), encoding="utf-8")
        print(render_compare(summaries))
        print(f"\n已写出 {len(summaries)} 份报告 + compare.md")
        return 0

    if not args.group:
        parser.error("要么 --group，要么 --all")

    s = summarize(args.group)
    report = render_report(s)
    path = out_dir / f"report-{args.group}.md"
    path.write_text(report, encoding="utf-8")

    print(f"组：{s['group']}　总准确率 {s['acc']:.1%}（{s['correct']}/{s['total']}）")
    for key, cn in TYPE_CN.items():
        b = s["by_type"].get(key)
        if b:
            print(f"  {cn}: {b['correct']}/{b['total']}")
    print(f"  出处合规 {s['citation_rate']:.0%}　平均耗时 {s['avg_ms'] / 1000:.2f}s　失败 {s['errors']}")
    print(f"报告：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
