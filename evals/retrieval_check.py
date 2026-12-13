"""第 1 步验收脚本：用文档里的原句去打检索接口，看能否命中对应段落。

对应七步实施第 1 步的验收标准：「用文档里的原句去检索，能命中对应段落。
命不中就先调切分长度，不要急着换模型。」

用法：
    # .env 里配 DATASET_API_KEY 与 DATASET_ID（知识库 → API 访问 页拿）
    python evals/retrieval_check.py
    python evals/retrieval_check.py --top-k 5 --threshold 0.4

命中率低于 80% 时，按这个顺序调：切分长度 → 重叠 → 换 embedding 模型（最后才换）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 每条：(检索用的原句, 期望命中的文档名关键字)
SAMPLES: list[tuple[str, str]] = [
    ("每逾期一日按合同总价的 0.5‰ 向甲方支付违约金", "01-软件开发合同"),
    ("合同总价为人民币壹佰捌拾陆万元整", "01-软件开发合同"),
    ("质保金于质保期满后 30 日内无息支付", "01-软件开发合同"),
    ("系统年可用性不低于 99.5%", "02-需求说明书"),
    ("功能点通过率须达到 100%", "02-需求说明书"),
    ("遗留问题共 7 项，其中 P2 级 5 项、P3 级 2 项", "03-初验报告"),
    ("试运行期为 30 个日历日", "03-初验报告"),
    ("每超时 1 次扣减当月服务费的 5%", "04-运维服务合同"),
]


def load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def retrieve(base_url: str, api_key: str, dataset_id: str, query: str, top_k: int) -> list[dict]:
    payload = {
        "query": query,
        "retrieval_model": {
            "search_method": "semantic_search",
            "reranking_enable": False,
            "top_k": top_k,
            "score_threshold_enabled": False,
        },
    }
    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/datasets/{dataset_id}/retrieve",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8")).get("records", [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="知识库召回验收")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--threshold", type=float, default=0.0, help="低于该分数的命中不算命中")
    args = parser.parse_args(argv)

    load_dotenv()
    base_url = args.base_url or os.getenv("DIFY_BASE_URL", "https://api.dify.ai/v1")
    api_key = os.getenv("DATASET_API_KEY", "")
    dataset_id = os.getenv("DATASET_ID", "")

    if not api_key or not dataset_id:
        print("[x] 缺 DATASET_API_KEY / DATASET_ID：在 Dify 知识库的「API 访问」页拿，写进 .env", file=sys.stderr)
        return 2

    hits = 0
    for query, expect in SAMPLES:
        try:
            records = retrieve(base_url, api_key, dataset_id, query, args.top_k)
        except urllib.error.HTTPError as exc:
            print(f"[x] {query[:20]}… HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')[:160]}")
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"[x] {query[:20]}… {type(exc).__name__}: {exc}")
            continue

        top_name = ""
        top_score = 0.0
        if records:
            seg = records[0].get("segment", {})
            top_name = (seg.get("document", {}) or {}).get("name", "")
            top_score = records[0].get("score") or 0.0

        ok = expect in top_name and top_score >= args.threshold
        hits += int(ok)
        flag = "ok  " if ok else "MISS"
        print(f"[{flag}] {query[:26]:<28} top1={top_name[:22]:<24} score={top_score:.3f}  期望={expect}")

    total = len(SAMPLES)
    rate = hits / total if total else 0
    print(f"\n命中率：{hits}/{total} = {rate:.0%}")
    if rate < 0.8:
        print("低于 80%：先调切分长度（500 / 800），再看重叠，最后才考虑换 embedding 模型。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
