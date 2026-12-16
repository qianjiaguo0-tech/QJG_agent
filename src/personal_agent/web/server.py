"""Loopback-only HTTP adapter; no browser-controlled tool registration."""
from __future__ import annotations

import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
from threading import Thread
from urllib.parse import urlsplit
import webbrowser

from ..chat.service import ChatService
from ..errors import Conflict
from ..storage.chat_sqlite import SQLiteChatStore
from .lock import DirectoryLock
from ..plugins.catalog import build_manager

STATIC = Path(__file__).parent / "static"
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css")}


class ChatHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port, service, loop, public=None):
        self.service, self.loop = service, loop
        self.public = public or {"mode": "mock", "model": "离线演示"}
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)

    def call(self, coroutine):
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout=10)
        except FutureTimeout:
            future.cancel()
            raise ValueError("请求超时，请重试") from None


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args):
        pass  # Do not log user messages or request bodies.

    def send_data(self, status, payload, content_type="application/json"):
        if content_type == "application/json":
            payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(payload)

    def authorized(self, mutation=False):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return False
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + host:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        if mutation and not secrets.compare_digest(self.headers.get("X-Chat-Token", ""), self.server.token):
            return False
        return True

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)

    def route(self, mutation):
        try:
            if not self.authorized(mutation):
                self.send_data(403, {"error": "请求来源或令牌无效"})
                # Closing with unread POST bytes can reset the socket on Windows
                # before the client receives the 403. Discard without parsing.
                if mutation and not self.headers.get("Transfer-Encoding"):
                    length = self.headers.get("Content-Length", "")
                    if length.isascii() and length.isdigit() and len(length) <= 6 and int(length) <= 131072:
                        self.connection.settimeout(0.2)
                        try:
                            self.rfile.read(int(length))
                        except OSError:
                            pass
                return
            path = urlsplit(self.path).path
            if not mutation and path in ASSETS:
                filename, mime = ASSETS[path]
                self.send_data(200, (STATIC / filename).read_bytes(), mime)
                return
            if not mutation and path == "/api/bootstrap":
                self.send_data(200, {"token": self.server.token, **self.server.public, "features": self.server.service.catalog()})
                return
            body = {}
            if mutation:
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    raise ValueError("只接受 JSON 请求")
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("不支持分块请求")
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 131072:
                    raise ValueError("请求大小不合法")
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("请求不完整")
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("请求必须为 JSON 对象")
            service = self.server.service
            if path == "/api/conversations":
                result = self.server.call(service.create(body.get("mode", "chat"), body.get("brief", ""), body.get("title", "新会话")) if mutation else service.list())
                self.send_data(201 if mutation else 200, result)
                return
            parts = path.strip("/").split("/")
            if len(parts) in (3, 4) and parts[:2] == ["api", "conversations"]:
                identifier = parts[2]
                if len(parts) == 3 and not mutation:
                    self.send_data(200, self.server.call(service.get(identifier)))
                    return
                if len(parts) == 4 and parts[3] == "workspace" and not mutation:
                    self.send_data(200, self.server.call(service.workspace(identifier)))
                    return
                if len(parts) == 4 and mutation:
                    if parts[3] == "actions":
                        self.send_data(200, self.server.call(service.action(identifier,body.get("action"),body.get("arguments",{}))))
                        return
                    if parts[3] == "messages":
                        result = self.server.call(service.send(identifier, body.get("content"), body.get("request_id")))
                        self.send_data(202, result)
                        return
                    if parts[3] == "cancel":
                        self.send_data(200, self.server.call(service.cancel(identifier)))
                        return
            self.send_data(404, {"error": "未找到资源"})
        except KeyError:
            self.send_data(404, {"error": "会话不存在"})
        except Conflict as error:
            self.send_data(409, {"error": str(error)})
        except (ValueError, UnicodeError):
            self.send_data(400, {"error": "请求无效：检查消息内容、长度和请求编号"})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self.send_data(500, {"error": "本地服务发生错误"})


def serve(data_dir: str, port: int = 8765, open_browser: bool = False, provider: str = "auto", profile: str | None = None):
    directory = Path(data_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with DirectoryLock(directory / "chat.lock"):
        loop = asyncio.new_event_loop()
        thread = Thread(target=loop.run_forever, name="chat-runtime", daemon=True)
        plugins = build_manager(data_dir=directory,provider=provider,profile=profile)
        service = ChatService(plugins, SQLiteChatStore(directory / "chat.sqlite3"))
        server = None
        try:
            server = ChatHTTPServer(port, service, loop)
            thread.start()
            server.call(service.start())
            server.public = plugins.services["runtime"][1].public
            url = f"http://127.0.0.1:{server.server_address[1]}"
            print(f"QJG Chat: {url} | {server.public['model']} | Ctrl+C to stop", flush=True)
            if open_browser:
                webbrowser.open(url)
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
        finally:
            if server:
                server.server_close()
            if thread.is_alive():
                asyncio.run_coroutine_threadsafe(service.close(), loop).result(timeout=5)
                loop.call_soon_threadsafe(loop.stop)
                thread.join(timeout=5)
            loop.close()
