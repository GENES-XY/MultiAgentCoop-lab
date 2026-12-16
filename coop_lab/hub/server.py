"""Read-only public catalogue, account-bound submissions and reviewer-only decisions."""
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
from pathlib import Path
import ssl
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from coop_lab.workbench import community as c, selector, studio
from pilot.config import canonical, digest
from .github import CALLBACK, Github
from .limits import RateLimiter
from .model import Hub, LimitExceeded, event
from .runner import execute


STATIC = Path(__file__).with_name("static")
ASSETS = {"/": ("index.html", "text/html"), "/hub.js": ("hub.js", "text/javascript"),
          "/hub.css": ("hub.css", "text/css")}


def make_server(root, port=8768, *, cert=None, key=None, public_origin=None):
    tls = github = None
    if bool(cert) != bool(key) or (public_origin is not None and not cert):
        raise ValueError("HTTPS 需要同时指定 --cert 和 --key。对外模式必须启用 HTTPS。")
    if cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key, password="")
    if public_origin is not None:
        origin = urlsplit(public_origin)
        if (not origin.hostname or origin.username is not None or origin.scheme != "https" or
                public_origin != "https://"+origin.netloc or any(ch.isspace() for ch in public_origin)):
            raise ValueError("请填写完整 HTTPS 站点地址，不带路径或结尾斜杠。")
        github = Github(public_origin, os.getenv("GITHUB_CLIENT_ID"), os.getenv("GITHUB_CLIENT_SECRET"))
    hub = Hub(root, secure=bool(github))
    limiter = RateLimiter()
    hashing = BoundedSemaphore(2)
    pool = None if github else ThreadPoolExecutor(max_workers=1)

    class Handler(BaseHTTPRequestHandler):
        timeout = 12

        def log_message(self, *_):
            pass

        def send(self, body, status=200, mime="application/json", cookie=None, *,
                 location=None, verifier=None, retry=None):
            data = body if isinstance(body, bytes) else canonical(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if github:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            if location:
                self.send_header("Location", location)
            if retry:
                self.send_header("Retry-After", str(retry))
            if verifier is not None:
                self.send_header("Set-Cookie", f"__Host-coop_oauth={verifier}; Secure; HttpOnly; Path=/; SameSite=Lax; Max-Age={600 if verifier else 0}")
            if cookie is not None:
                flags = "Path=/; Secure; SameSite=Lax" if tls else "Path=/api; SameSite=Strict"
                self.send_header("Set-Cookie", f"{self.server.cookie}={cookie}; {flags}; HttpOnly; Max-Age={43200 if cookie else 0}")
            self.end_headers()
            self.wfile.write(data)

        def handle_route(self, write):
            host = self.headers.get("Host")
            if host not in self.server.hosts or len(self.headers.get_all("Host")) != 1:
                return self.send({"error": "请使用配置的站点入口。"}, 403)
            expected = ("https://" if tls else "http://")+host
            try:
                request = urlsplit(self.path)
                path = request.path
                ip = self.client_address[0]
                if github:
                    # Only a loopback TLS reverse proxy that overwrites X-Real-IP is supported.
                    sent = self.headers.get_all("X-Real-IP", [])
                    c.require(len(sent) == 1, "请通过站点反向代理访问。")
                    ip = str(ip_address(sent[0]))
                limiter.check(ip, path, write)
                if write and (self.headers.get_all("Origin", [] if github else [expected]) != [expected] or
                              self.headers.get("X-Coop-Hub") != "1" or self.headers.get_content_type() != "application/json"):
                    return self.send({"error": "请从本站提交。"}, 403)
                jar = SimpleCookie(self.headers.get("Cookie", ""))
                token = jar[self.server.cookie].value if self.server.cookie in jar else ""
                if not write:
                    if github and path == "/api/github":
                        location, verifier = github.start(hub)
                        return self.send(b"", 303, location=location, verifier=verifier)
                    if github and path == CALLBACK:
                        browser = jar.get("__Host-coop_oauth")
                        try:
                            new = github.finish(hub, request.query, browser and browser.value)
                        except (PermissionError, ValueError):
                            return self.send(b"", 303, location="/#login-failed", verifier="")
                        hub.logout(token)
                        return self.send(b"", 303, cookie=new, location="/#home", verifier="")
                    if path in ASSETS:
                        name, mime = ASSETS[path]
                        return self.send((STATIC / name).read_bytes(), mime=mime)
                    if path == "/api/demo":
                        return self.send((STATIC.parents[2] / "examples" / "community-shop.json").read_bytes())
                    if path == "/api/board":
                        data = hub.view(token)
                        for row in data["records"]:
                            for loss in row["data"].get("losses", []):
                                loss["hash"] = digest(loss)
                        return self.send(dict(data, https=bool(tls), tasks=list(c.TASKS.values()),
                                              templates=dict(studio.EXAMPLES, selector=selector.EXAMPLE)))
                    if path.startswith("/api/package/"):
                        return self.send(hub.package(int(path.split("/")[-1])))
                else:
                    if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
                        return self.send({"error": "请提供唯一的请求体长度。"}, 400)
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= 100000:
                        return self.send({"error": "一次提交最多 100 KB。"}, 413)
                    raw = self.rfile.read(size)
                    c.require(len(raw) == size, "请求内容不完整。")
                    body = json.loads(raw)
                    c.require(isinstance(body, dict))
                    if path in ("/api/login", "/api/register"):
                        if github:
                            return self.send({"error": "请使用 GitHub 登录。"}, 403)
                        with hashing:
                            new = hub.login(body["name"], body["password"], path == "/api/register")
                        hub.logout(token)
                        return self.send({"ok": True}, cookie=new)
                    if path == "/api/logout":
                        hub.logout(token)
                        return self.send({"ok": True}, cookie="")
                    if path == "/api/submit":
                        key = hub.submit(token, body)
                        if pool and body["kind"] == "review":
                            pool.submit(execute, hub, key)
                        return self.send({"id": key}, 201)
                    if path == "/api/moderate":
                        key = body["id"]
                        queued = hub.moderate(token, key, body["decision"], body["reason"], body.get("as_user"))
                        if pool and queued:
                            pool.submit(execute, hub, key)
                        return self.send({"id": key})
                self.send({"error": "没有此入口。"}, 404)
            except LimitExceeded as exc:
                self.send({"error": str(exc)}, 429, retry=exc.retry)
            except ConnectionError as exc:
                self.send({"error": str(exc)}, 503, retry=10)
            except PermissionError as exc:
                self.send({"error": str(exc)}, 403)
            except (ValueError, TypeError, CookieError, KeyError, RecursionError, OverflowError) as exc:
                self.send({"error": str(exc)[:180] if type(exc) is ValueError else "请检查提交内容。"}, 400)

        def do_GET(self):
            self.handle_route(False)

        def do_POST(self):
            self.handle_route(True)

    class Server(ThreadingHTTPServer):
        slots = BoundedSemaphore(32)

        def process_request(self, request, address):
            if not self.slots.acquire(blocking=False):
                return self.close_request(request)
            super().process_request(request, address)

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                self.slots.release()

        def server_close(self):
            super().server_close()
            if pool:
                pool.shutdown()

    server = Server(("127.0.0.1", port), Handler)
    if tls:
        server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    server.hub = hub
    server.hosts = {origin.netloc} if github else {f"{name}:{server.server_port}" for name in ("127.0.0.1", "localhost")}
    server.cookie = ("__Host-" if tls else "") + f"coop_hub_{server.server_port}"
    if github:
        return server
    with hub.db(write=True) as db:
        for row in db.execute("SELECT id, status FROM posts WHERE status IN ('running','queued')").fetchall():
            if row["status"] == "running":
                event(db, row["id"], None, "failed", "服务中断，请重新提交。原记录已保留。")
            else:
                pool.submit(execute, hub, row["id"])
    return server
