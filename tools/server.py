"""把 doc_tools 里的两个函数暴露成 HTTP 接口，供 Dify 自定义工具调用。

只用 Python 标准库，不装任何依赖就能跑：
    python tools/server.py                 # http://127.0.0.1:8000
    python tools/server.py --port 8080 --public

Dify Cloud 需要公网地址，用隧道暴露（见 docs/02-Dify配置指南.md 第 4 节）：
    cloudflared tunnel --url http://localhost:8000
    ngrok http 8000

鉴权：设置环境变量 TOOL_TOKEN 后，请求需带 Authorization: Bearer <token>。
本地调试可以不开；一旦用隧道暴露到公网，建议打开。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from doc_tools import calc_due_date, summarize_amounts  # noqa: E402

TOKEN = os.getenv("TOOL_TOKEN", "").strip()
SCHEMA_PATH = Path(__file__).resolve().parent / "openapi.json"


def _require(data: dict[str, Any], key: str, typ: type) -> Any:
    if key not in data or data[key] is None:
        raise ValueError(f"缺少参数 {key}")
    value = data[key]
    if typ is int and isinstance(value, bool):
        raise ValueError(f"参数 {key} 必须是整数")
    if typ is str:
        return str(value)
    if typ is bool:
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes", "是")
        return bool(value)
    return typ(value)


def _handle_calc_due_date(body: dict[str, Any]) -> dict[str, Any]:
    return calc_due_date(
        start_date=_require(body, "start_date", str),
        duration_days=_require(body, "duration_days", int),
        include_start_day=_require(body, "include_start_day", bool) if "include_start_day" in body else True,
        extension_days=_require(body, "extension_days", int) if "extension_days" in body else 0,
    )


def _handle_summarize_amounts(body: dict[str, Any]) -> dict[str, Any]:
    total = _require(body, "total_amount", float)
    items = body.get("items")
    if not items and body.get("items_json"):
        try:
            items = json.loads(body["items_json"])
        except json.JSONDecodeError as exc:
            raise ValueError(f"items_json 不是合法 JSON：{exc}") from exc
        if isinstance(items, dict):
            items = items.get("items", [])
    if not isinstance(items, list) or not items:
        raise ValueError("items 和 items_json 至少要给一个，且为非空数组")
    return summarize_amounts(total_amount=total, items=items)


ROUTES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "/calc_due_date": _handle_calc_due_date,
    "/summarize_amounts": _handle_summarize_amounts,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "DocQATools/1.0"

    def _send(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _auth_ok(self) -> bool:
        if not TOKEN:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/health":
            self._send(200, {"ok": True, "service": "doc-qa-tools", "auth": bool(TOKEN), "routes": list(ROUTES)})
        elif path in ("/openapi.json", "/schema"):
            if SCHEMA_PATH.exists():
                self._send(200, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
            else:
                self._send(404, {"ok": False, "error": "openapi.json 不存在"})
        else:
            self._send(404, {"ok": False, "error": f"未知路径 {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        handler = ROUTES.get(path)
        if handler is None:
            self._send(404, {"ok": False, "error": f"未知路径 {path}"})
            return
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "鉴权失败：请检查 Authorization 头"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._send(400, {"ok": False, "error": f"请求体不是合法 JSON：{exc}"})
            return
        if not isinstance(body, dict):
            self._send(400, {"ok": False, "error": "请求体必须是 JSON 对象"})
            return

        # 工具报错统一返回 200 + ok=false，让模型看到错误信息自行重试，而不是直接失败
        try:
            result = handler(body)
        except (ValueError, TypeError) as exc:
            self._send(200, {"ok": False, "error": str(exc)})
            return
        self._send(200, {"ok": True, **result})

    def log_message(self, fmt: str, *args: Any) -> None:  # 精简日志，Dify 会打很多请求
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--public", action="store_true", help="监听 0.0.0.0，供隧道转发")
    args = parser.parse_args()

    host = "0.0.0.0" if args.public else args.host
    server = ThreadingHTTPServer((host, args.port), Handler)
    print(f"工具服务已启动：http://{host}:{args.port}")
    print(f"  健康检查  GET  http://127.0.0.1:{args.port}/health")
    print(f"  交付日    POST http://127.0.0.1:{args.port}/calc_due_date")
    print(f"  金额校验  POST http://127.0.0.1:{args.port}/summarize_amounts")
    print(f"  鉴权      {'开启' if TOKEN else '关闭（本地调试）'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
