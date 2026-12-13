"""跑测试集：把 questions.jsonl 逐题打到 Dify 应用，记录回答、耗时、召回片段。

用法：
    python evals/run_eval.py --group baseline --note "切分600/重叠100; topk3; 提示词v2"
    python evals/run_eval.py --group baseline --mock      # 无 key 时验证整条流水线

环境变量（也可写在 .env）：
    DIFY_BASE_URL  默认 https://api.dify.ai/v1
    DIFY_API_KEY   应用 API Key（应用 → 访问 API 页拿，形如 app-xxxx）
    DIFY_USER      调用者标识，随便填，默认 eval-runner

结果写到 evals/results/<group>.jsonl 与 <group>.meta.json。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = ROOT / "evals" / "questions.jsonl"
RESULTS_DIR = ROOT / "evals" / "results"

DEFAULTS = {"DIFY_BASE_URL": "https://api.dify.ai/v1", "DIFY_USER": "eval-runner"}

# mock 模式下故意答错的题，用来验证判分脚本真的能区分对错（不是全绿）
MOCK_WRONG = {
    "F02": "预付款为合同总价的 40%，即 744,000.00 元。（《01-软件开发合同》，第 3 段）",
    "C02": "最终交付日为 2025 年 7 月 7 日。（《01-软件开发合同》，第 2 段）",
    "M02": "支持。平台门禁模块支持人脸识别红外测温一体化核验，测温误差不超过 0.3℃。（《02-需求说明书》，第 5 段）",
}


def load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_questions(limit: int | None = None) -> list[dict[str, Any]]:
    rows = []
    for line in QUESTIONS_PATH.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    if limit:
        rows = rows[:limit]
    return rows


def ask_dify(base_url: str, api_key: str, user: str, query: str, timeout: int = 180, stream: bool = True) -> dict[str, Any]:
    """调用 Dify 服务 API。

    Agent 类型应用只支持 streaming（blocking 会返回 400），所以默认走流式，
    把 data: 事件里的 answer 片段拼起来，效果和 blocking 一样。
    """
    payload: dict[str, Any] = {
        "inputs": {},
        "query": query,
        "response_mode": "streaming" if stream else "blocking",
        "conversation_id": "",
        "user": user,
    }
    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/chat-messages",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    if not stream:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    parts: dict[str, list[str]] = {"agent_message": [], "message": [], "text_chunk": []}
    conversation_id = ""
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                continue
            kind = event.get("event")
            conversation_id = event.get("conversation_id") or conversation_id
            if kind in parts:
                parts[kind].append(event.get("answer") or event.get("delta") or "")
            elif kind == "message_end":
                break

    # Agent 应用会同时发 agent_message 和 message 两类事件，内容重复，只取一类
    for kind in ("agent_message", "message", "text_chunk"):
        if parts[kind]:
            return {"answer": "".join(parts[kind]), "conversation_id": conversation_id, "metadata": {}}
    return {"answer": "", "conversation_id": conversation_id, "metadata": {}}


def mock_answer(q: dict[str, Any]) -> str:
    if q["id"] in MOCK_WRONG:
        return MOCK_WRONG[q["id"]]
    if q["type"] == "missing":
        return f"文档未提及相关内容。{q['expected'].split('。')[0]}。（《{q['doc']}》，第 9 段）"
    return f"{q['expected']}。（《{q['doc']}》，第 3 段）"


def run(group: str, args: argparse.Namespace) -> int:
    load_dotenv()
    base_url = args.base_url or os.getenv("DIFY_BASE_URL", DEFAULTS["DIFY_BASE_URL"])
    api_key = args.api_key or os.getenv("DIFY_API_KEY", "")
    user = args.user or os.getenv("DIFY_USER", DEFAULTS["DIFY_USER"])

    if not args.mock and not api_key:
        print("[x] 没有 DIFY_API_KEY：先在 Dify 应用「访问 API」页拿 key 写进 .env，或加 --mock 验证流水线", file=sys.stderr)
        return 2

    questions = load_questions(args.limit)
    only_ids = {x.strip() for x in (args.only or "").split(",") if x.strip()}
    if only_ids:
        questions = [q for q in questions if q["id"] in only_ids]
        if not questions:
            print(f"[x] --only 没匹配到任何题号：{args.only}", file=sys.stderr)
            return 2
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"{group}.jsonl"

    meta = {
        "group": group,
        "note": args.note,
        "model": args.model,
        "prompt": args.prompt,
        "chunk": args.chunk,
        "top_k": args.top_k,
        "mock": bool(args.mock),
        "base_url": base_url,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(questions),
    }
    (RESULTS_DIR / f"{group}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    records: list[dict[str, Any]] = []
    ok = 0
    tmp_path = out_path.with_suffix(".tmp.jsonl")
    with tmp_path.open("w", encoding="utf-8") as fh:
        for idx, q in enumerate(questions, 1):
            started = time.perf_counter()
            record: dict[str, Any] = {
                "id": q["id"],
                "type": q["type"],
                "doc": q["doc"],
                "question": q["question"],
                "group": group,
                "answer": "",
                "elapsed_ms": 0,
                "resources": [],
                "error": None,
            }
            try:
                if args.mock:
                    time.sleep(0.01)
                    record["answer"] = mock_answer(q)
                else:
                    resp = ask_dify(base_url, api_key, user, q["question"], timeout=args.timeout)
                    record["answer"] = (resp.get("answer") or "").strip()
                    md = resp.get("metadata") or {}
                    record["resources"] = [
                        {
                            "document": (r.get("document_name") or "")[:60],
                            "score": r.get("score"),
                            "segment": (r.get("content") or "")[:80],
                        }
                        for r in (md.get("retriever_resources") or [])
                    ]
                    record["conversation_id"] = resp.get("conversation_id")
                ok += 1
            except urllib.error.HTTPError as exc:
                record["error"] = f"HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')[:300]}"
            except Exception as exc:  # noqa: BLE001 - 单题失败不中断整轮
                record["error"] = f"{type(exc).__name__}: {exc}"

            record["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
            records.append(record)
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()

            flag = "ok " if not record["error"] else "ERR"
            snippet = record["answer"].replace("\n", " ")[:36]
            print(f"[{idx:02d}/{len(questions)}] {flag} {q['id']:<4} {record['elapsed_ms']:>5}ms  {snippet}")

            if args.delay and idx < len(questions):
                time.sleep(args.delay)

    # --only 补跑时合并进已有结果，保持原顺序
    if only_ids and out_path.exists():
        old = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        merged_by_id = {r["id"]: r for r in old}
        merged_by_id.update({r["id"]: r for r in records})
        order = [r["id"] for r in old] + [r["id"] for r in records if r["id"] not in {o["id"] for o in old}]
        final = [merged_by_id[i] for i in order if i in merged_by_id]
    else:
        final = records

    out_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in final) + "\n", encoding="utf-8"
    )
    tmp_path.unlink(missing_ok=True)

    failed = len(records) - ok
    print(f"\n完成：{len(records)} 题，请求成功 {ok}，失败 {failed}")
    print(f"结果：{out_path}")
    if failed:
        print("失败题请看 jsonl 里的 error 字段；常见原因是 key 失效、应用未发布、并发限流。")
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跑 Dify 应用测试集")
    parser.add_argument("--group", required=True, help="实验组名，如 baseline / g1 / g2 / g3")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 题")
    parser.add_argument("--delay", type=float, default=0.5, help="每题间隔秒数，避免限流")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--mock", action="store_true", help="不调 Dify，用桩数据验证流水线")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--user", default=None)
    parser.add_argument("--note", default="", help="实验条件备注，会写进 meta")
    parser.add_argument("--model", default="", help="本轮用的模型，如 deepseek-chat")
    parser.add_argument("--prompt", default="", help="提示词版本，如 v2")
    parser.add_argument("--chunk", default="", help="切分设置，如 600/100")
    parser.add_argument("--top-k", default="", help="召回数量，如 3")
    parser.add_argument("--only", default="", help="只补跑指定题号，逗号分隔，如 F09,C05；会合并进已有结果")
    args = parser.parse_args(argv)
    return run(args.group, args)


if __name__ == "__main__":
    raise SystemExit(main())
