#!/usr/bin/env python3
"""Zero-dependency LAN server + same-origin /api/* proxy for XHS Studio Mobile Web.

Usage (on your Mac, alongside `python3 server/app.py`):
    python3 marketing/xhs-studio/serve_mobile.py
    python3 marketing/xhs-studio/serve_mobile.py --port 4195 --backend http://127.0.0.1:4180

Features:
- Serves `marketing/xhs-studio/index.html` (and safe static assets in that folder)
  on `0.0.0.0:4195` so your phone on the same Wi-Fi can open it directly.
- Proxies `/api/*` requests to `server/app.py` (default `http://127.0.0.1:4180`)
  under the same origin — zero CORS errors and zero edits to `server/app.py`.
- Injects `window.__YOULUME_SAME_ORIGIN_API__ = true` into served HTML so the
  upload modal automatically fills the backend API address.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

STUDIO_DIR = Path(__file__).resolve().parent
MAX_PROXY_BODY = 10 * 1024 * 1024
ALLOWED_EXTS = {".html", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".css", ".js", ".json"}
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "host",
}


def detect_lan_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except OSError:
        return "127.0.0.1"


def make_handler(default_html: Path, backend_base: str):
    backend = backend_base.rstrip("/")

    class StudioProxyHandler(BaseHTTPRequestHandler):
        server_version = "YoulumeXhsStudio/1.0"

        def log_message(self, fmt: str, *args) -> None:
            print(f"[studio] {self.address_string()} {fmt % args}")

        def _send_json(self, payload: dict, status: int) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _proxy_api(self) -> None:
            target = f"{backend}{self.path}"
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > MAX_PROXY_BODY:
                self._send_json(
                    {"error": {"code": "INVALID_SIZE", "message": "请求体超过 10 MB 限制"}},
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return
            body = self.rfile.read(length) if length > 0 else None
            headers = {
                k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP
            }
            req = urllib.request.Request(
                target,
                data=body,
                headers=headers,
                method=self.command,
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = resp.read()
                    self.send_response(resp.status)
                    self.send_header(
                        "Content-Type",
                        resp.headers.get("Content-Type", "application/json; charset=utf-8"),
                    )
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
            except urllib.error.HTTPError as err:
                data = err.read()
                self.send_response(err.code)
                self.send_header(
                    "Content-Type",
                    err.headers.get("Content-Type", "application/json; charset=utf-8"),
                )
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
            except urllib.error.URLError as err:
                self._send_json(
                    {
                        "error": {
                            "code": "BACKEND_UNREACHABLE",
                            "message": (
                                f"无法连接后端 {backend}（{err.reason}）。"
                                "请先启动 `python3 server/app.py`。"
                            ),
                        }
                    },
                    HTTPStatus.BAD_GATEWAY,
                )

        def _serve_static(self) -> None:
            parsed = urlparse(self.path)
            rel = unquote(parsed.path)
            if rel in {"", "/"}:
                file_path = default_html
            else:
                rel_clean = rel.lstrip("/")
                candidate = (STUDIO_DIR / rel_clean).resolve()
                try:
                    candidate.relative_to(STUDIO_DIR)
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if "backups" in candidate.parts or candidate.name.startswith("."):
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if candidate.suffix.lower() not in ALLOWED_EXTS or not candidate.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                file_path = candidate

            if not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "HTML file not found")
                return

            if file_path.suffix.lower() == ".html":
                html = file_path.read_text(encoding="utf-8")
                flag = "<script>window.__YOULUME_SAME_ORIGIN_API__ = true;</script>"
                if "</head>" in html and flag not in html:
                    html = html.replace("</head>", f"  {flag}\n</head>", 1)
                data = html.encode("utf-8")
                ctype = "text/html; charset=utf-8"
            else:
                data = file_path.read_bytes()
                ctype = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
            self.end_headers()

        def do_HEAD(self) -> None:
            if self.path.startswith("/api/"):
                self._proxy_api()
            else:
                self._serve_static()

        def do_GET(self) -> None:
            if self.path.startswith("/api/"):
                self._proxy_api()
            else:
                self._serve_static()

        def do_POST(self) -> None:
            if self.path.startswith("/api/"):
                self._proxy_api()
            else:
                self._send_json(
                    {"error": {"code": "METHOD_NOT_ALLOWED", "message": "仅 /api/* 支持 POST"}},
                    HTTPStatus.METHOD_NOT_ALLOWED,
                )

    return StudioProxyHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve XHS Studio for Mobile Web with same-origin /api proxy")
    parser.add_argument("--host", default=os.environ.get("XHS_STUDIO_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("XHS_STUDIO_PORT", "4195")))
    parser.add_argument("--backend", default=os.environ.get("TRAIL_BACKEND_URL", "http://127.0.0.1:4180"))
    parser.add_argument("--html", default=str(STUDIO_DIR / "index.html"))
    args = parser.parse_args()

    html_path = Path(args.html).resolve()
    if not html_path.is_file():
        raise SystemExit(f"找不到 HTML 文件：{html_path}\n请先运行：python3 marketing/xhs-studio/generate_xhs.py --bundle-default")

    handler = make_handler(html_path, args.backend)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    lan_ip = detect_lan_ip()
    print("有路么 · 小红书 Mobile Web 工坊已启动（同源 API 代理）")
    print(f"  本机预览：http://127.0.0.1:{args.port}/")
    print(f"  手机访问（同一 Wi-Fi）：http://{lan_ip}:{args.port}/")
    print(f"  API 代理：/api/* -> {args.backend.rstrip('/')}/api/*")
    print("  提示：iOS Safari 下 HTTP 局域网支持「一键复制文案 + 长按相册保存 + ZIP 打包」；")
    print("        如需多图系统分享直存相册，请使用 HTTPS（如 Tailscale/Cloudflare Tunnel）。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。")


if __name__ == "__main__":
    main()
