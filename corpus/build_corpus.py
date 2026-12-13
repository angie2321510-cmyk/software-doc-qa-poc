"""把 markdown 转成 Dify 可直接上传的 .docx。

为什么走 docx 而不是 pdf：
- Dify 对 docx 的文本层解析最稳，不会出现 PDF 字体/编码丢失；
- docx 可以用 python-docx 纯代码生成，整条链路可复现、可 diff；
- 需要 PDF 时，用 Word / WPS 打开生成的 docx「另存为 PDF」即可（见 docs/02-Dify配置指南.md）。

用法：
    python corpus/build_corpus.py              # 生成到 corpus/docx/
    python corpus/build_corpus.py --pdf-hint   # 生成后打印转 PDF 的提示

支持的 markdown 子集：标题（#/##/###）、段落、表格、有序/无序列表、引用块、
围栏代码块、行内 **加粗** 与 `代码`。够用就好，不做完整解析。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

SRC_DIR = Path(__file__).resolve().parent / "src"
OUT_DIR = Path(__file__).resolve().parent / "docx"

CN_FONT = "宋体"
CN_HEADING_FONT = "黑体"
MONO_FONT = "Consolas"

INLINE_RE = re.compile(r"(\*\*.+?\*\*|`[^`]+?`)")


def _set_run_font(run, name: str, size: float | None = None, bold: bool | None = None) -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold


def _style_document(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = CN_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)
    for level, size in ((1, 18), (2, 14), (3, 12)):
        style = doc.styles[f"Heading {level}"]
        style.font.name = CN_HEADING_FONT
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.element.rPr.rFonts.set(qn("w:eastAsia"), CN_HEADING_FONT)


def _strip_markers(text: str) -> str:
    return text.replace("**", "").replace("`", "")


def _add_rich_runs(para, text: str, size: float, base_bold: bool = False) -> None:
    """处理 **加粗** 与 `代码`，其余按普通文本。"""
    for piece in INLINE_RE.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**"):
            run = para.add_run(piece[2:-2])
            _set_run_font(run, CN_FONT, size, True)
        elif piece.startswith("`") and piece.endswith("`"):
            run = para.add_run(piece[1:-1])
            _set_run_font(run, MONO_FONT, size - 0.5, base_bold)
        else:
            run = para.add_run(piece)
            _set_run_font(run, CN_FONT, size, base_bold)


def _is_table_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\s*\|?[\s:\-|]+\|?\s*", line)) and "---" in line


def _split_row(line: str) -> list[str]:
    return [_strip_markers(c.strip()) for c in line.strip().strip("|").split("|")]


def _add_table(doc: Document, rows: list[list[str]]) -> None:
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=cols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for row_cells in rows:
        cells = table.add_row().cells
        for idx in range(cols):
            text = row_cells[idx] if idx < len(row_cells) else ""
            para = cells[idx].paragraphs[0]
            run = para.add_run(text)
            _set_run_font(run, CN_FONT, 9)
    doc.add_paragraph()


def _add_code_block(doc: Document, lines: list[str]) -> None:
    if not lines:
        return
    para = doc.add_paragraph()
    para.paragraph_format.space_after = Pt(6)
    para.paragraph_format.left_indent = Pt(12)
    for i, line in enumerate(lines):
        run = para.add_run(line)
        _set_run_font(run, MONO_FONT, 8.5)
        if i < len(lines) - 1:
            run.add_break()
    doc.add_paragraph()


def markdown_to_docx(md_path: Path, out_path: Path) -> None:
    doc = Document()
    _style_document(doc)
    lines = md_path.read_text(encoding="utf-8-sig").splitlines()

    i = 0
    table_buffer: list[list[str]] = []
    code_buffer: list[str] = []
    in_code = False

    def flush_table() -> None:
        nonlocal table_buffer
        if table_buffer:
            _add_table(doc, table_buffer)
            table_buffer = []

    while i < len(lines):
        line = lines[i].rstrip()

        if line.strip().startswith("```"):
            if in_code:
                _add_code_block(doc, code_buffer)
                code_buffer, in_code = [], False
            else:
                flush_table()
                in_code = True
            i += 1
            continue

        if in_code:
            code_buffer.append(line)
            i += 1
            continue

        if line.startswith("|") and line.count("|") >= 2:
            if _is_table_separator(line):
                i += 1
                continue
            table_buffer.append(_split_row(line))
            i += 1
            continue
        flush_table()

        if not line.strip() or line.strip() in ("---", "***"):
            i += 1
            continue

        heading = re.match(r"^(#{1,3})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1))
            text = _strip_markers(heading.group(2).strip())
            if level == 1:
                para = doc.add_paragraph()
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = para.add_run(text)
                _set_run_font(run, CN_HEADING_FONT, 18, True)
            else:
                h = doc.add_heading(level=level, text=text)
                for run in h.runs:
                    _set_run_font(run, CN_HEADING_FONT, 14 if level == 2 else 12, True)
            i += 1
            continue

        # 引用块：去掉 > 前缀，缩小字号
        if line.lstrip().startswith(">"):
            text = line.lstrip().lstrip(">").strip()
            if text:
                para = doc.add_paragraph()
                para.paragraph_format.left_indent = Pt(18)
                _add_rich_runs(para, text, 9.5)
            i += 1
            continue

        bullet = re.match(r"^[-*]\s+(.*)$", line)
        numbered = re.match(r"^(\d+)[.、]\s+(.*)$", line)
        checklist = re.match(r"^-\s+\[[ xX]\]\s+(.*)$", line)

        para = doc.add_paragraph()
        para.paragraph_format.space_after = Pt(4)
        if checklist:
            _add_rich_runs(para, "☐ " + checklist.group(1), 10.5)
            para.paragraph_format.left_indent = Pt(12)
        elif bullet:
            _add_rich_runs(para, "· " + bullet.group(1), 10.5)
            para.paragraph_format.left_indent = Pt(12)
        elif numbered:
            _add_rich_runs(para, f"{numbered.group(1)}. {numbered.group(2)}", 10.5)
            para.paragraph_format.left_indent = Pt(12)
        else:
            para.paragraph_format.first_line_indent = Pt(21)
            _add_rich_runs(para, line.strip(), 10.5)
        i += 1

    flush_table()
    if in_code and code_buffer:
        _add_code_block(doc, code_buffer)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="markdown 转 docx")
    parser.add_argument("--pdf-hint", action="store_true", help="生成后提示如何转 PDF")
    args = parser.parse_args(argv)

    sources = sorted(SRC_DIR.glob("*.md"))
    if not sources:
        print(f"[x] {SRC_DIR} 下没有 .md 语料", file=sys.stderr)
        return 1

    for md in sources:
        out = OUT_DIR / f"{md.stem}.docx"
        markdown_to_docx(md, out)
        chars = len(md.read_text(encoding="utf-8-sig"))
        print(f"[+] {out.name}  ({chars} 字)")

    print(f"\n共生成 {len(sources)} 份，目录：{OUT_DIR}")
    if args.pdf_hint:
        print("转 PDF：用 Word / WPS 打开后「文件 → 另存为 → PDF」，不要用在线转换站（会丢字体）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
