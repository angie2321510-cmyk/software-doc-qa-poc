"""把评测报告渲染成两张 PNG，方便存手机里当演示备份。

    python evals/make_report_images.py --group baseline

产出：
    evals/results/shot-metrics-<group>.png   指标卡（准确率、拒答、耗时）
    evals/results/shot-table-<group>.png     20 题逐题判定表

为什么要有图片：线下演示断网、模型抽风、或对方只想快速看一眼时，
掏出手机翻两张图，比现场敲命令可靠。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

from score import TYPE_CN, grade, load_questions, load_records, summarize  # noqa: E402

FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
BG = (255, 255, 255)
FG = (32, 33, 36)
MUTED = (110, 115, 125)
ACCENT = (22, 93, 255)
OK = (22, 140, 70)
BAD = (200, 40, 40)
LINE = (228, 231, 236)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_PATH, size)


def render_metrics(group: str) -> Path:
    s = summarize(group)
    meta = s["meta"]
    rows = [
        ("总准确率", f"{s['acc']:.1%}（{s['correct']}/{s['total']}）"),
        ("事实题（12）", f"{s['by_type'].get('fact', {}).get('correct', 0)}/{s['by_type'].get('fact', {}).get('total', 0)}"),
        ("跨段推理（5）", f"{s['by_type'].get('cross', {}).get('correct', 0)}/{s['by_type'].get('cross', {}).get('total', 0)}"),
        ("无答案拒答（3）", f"{s['by_type'].get('missing', {}).get('correct', 0)}/{s['by_type'].get('missing', {}).get('total', 0)}"),
        ("出处合规率", f"{s['citation_rate']:.0%}"),
        ("平均耗时", f"{s['avg_ms'] / 1000:.1f} 秒"),
        ("P95 耗时", f"{s['p95_ms'] / 1000:.1f} 秒"),
        ("请求失败", str(s["errors"])),
    ]

    w, row_h, top = 900, 62, 190
    h = top + row_h * len(rows) + 90
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)

    d.rectangle([0, 0, w, 8], fill=ACCENT)
    d.text((48, 46), "交付文档问答助手 · 评测结果", font=font(34), fill=FG)
    d.text(
        (48, 100),
        f"模型 {meta.get('model') or '-'}　提示词 {meta.get('prompt') or '-'}　20 题测试集",
        font=font(19),
        fill=MUTED,
    )

    y = top
    for name, value in rows:
        d.line([48, y - 14, w - 48, y - 14], fill=LINE, width=1)
        d.text((48, y), name, font=font(23), fill=MUTED)
        color = OK if name in ("总准确率", "无答案拒答（3）", "出处合规率") else FG
        tw = d.textlength(value, font=font(26))
        d.text((w - 48 - tw, y - 2), value, font=font(26), fill=color)
        y += row_h

    d.text(
        (48, h - 56),
        "逐题预期 / 实际回答 / 判定理由见同名 report 文件",
        font=font(17),
        fill=MUTED,
    )
    out = ROOT / "evals" / "results" / f"shot-metrics-{group}.png"
    img.save(out)
    return out


def render_table(group: str) -> Path:
    questions = load_questions()
    records = load_records(group)
    rows = []
    for rec in records:
        q = questions[rec["id"]]
        verdict = grade(q, rec)
        manual = rec.get("manual")
        correct = verdict["correct"] if manual not in ("correct", "wrong") else manual == "correct"
        rows.append((rec["id"], TYPE_CN[q["type"]], q["question"], correct, rec["elapsed_ms"]))

    w = 1180
    head_h, row_h, pad = 176, 56, 40
    h = head_h + row_h * len(rows) + 60
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)

    d.rectangle([0, 0, w, 8], fill=ACCENT)
    d.text((pad, 40), "20 题逐题判定", font=font(30), fill=FG)
    d.text((pad, 88), "√ 答对　　× 答错（含答不全）", font=font(18), fill=MUTED)

    cols = [(pad, 90), (pad + 110, 150), (pad + 270, 640), (pad + 930, 90), (pad + 1030, 110)]
    y = head_h
    d.text((cols[0][0], y - 46), "编号", font=font(18), fill=MUTED)
    d.text((cols[1][0], y - 46), "类型", font=font(18), fill=MUTED)
    d.text((cols[2][0], y - 46), "问题", font=font(18), fill=MUTED)
    d.text((cols[3][0], y - 46), "判定", font=font(18), fill=MUTED)
    d.text((cols[4][0], y - 46), "耗时", font=font(18), fill=MUTED)

    for idx, (qid, qtype, question, correct, ms) in enumerate(rows):
        if idx % 2 == 0:
            d.rectangle([0, y - 8, w, y + row_h - 8], fill=(248, 249, 251))
        d.text((cols[0][0], y), qid, font=font(20), fill=FG)
        d.text((cols[1][0], y), qtype, font=font(19), fill=MUTED)
        text = question if len(question) <= 24 else question[:23] + "…"
        d.text((cols[2][0], y), text, font=font(20), fill=FG)
        mark = "√" if correct else "×"
        d.text((cols[3][0] + 6, y), mark, font=font(24), fill=OK if correct else BAD)
        d.text((cols[4][0], y), f"{ms / 1000:.1f}s", font=font(19), fill=MUTED)
        y += row_h

    out = ROOT / "evals" / "results" / f"shot-table-{group}.png"
    img.save(out)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", default="baseline")
    args = parser.parse_args()
    a = render_metrics(args.group)
    b = render_table(args.group)
    print(f"[+] {a}")
    print(f"[+] {b}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
