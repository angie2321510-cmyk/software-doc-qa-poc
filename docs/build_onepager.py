"""把 docs/01-方案说明.md 导出成一页 docx（面试可打印、可发 PDF）。

    python docs/build_onepager.py

复用 corpus/build_corpus.py 里的 markdown 转换器，不重复实现。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "corpus"))

from build_corpus import markdown_to_docx  # noqa: E402

SRC = ROOT / "docs" / "01-方案说明.md"
OUT = ROOT / "docs" / "01-方案说明.docx"


def main() -> int:
    if not SRC.exists():
        print(f"[x] 找不到 {SRC}")
        return 1
    markdown_to_docx(SRC, OUT)
    print(f"[+] {OUT}  （约 {len(SRC.read_text(encoding='utf-8'))} 字的源文件）")
    print("打印前用 Word 检查是否刚好一页；超了就删掉「时间」一节。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
