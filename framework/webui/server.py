"""Local panel with a separate, session-only token reveal action."""
import hmac
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

from ..config import LOOPBACK

COOKIE = "cateye_session"
PAGE = Path(__file__).parent / "static" / "index.html"


def same(a, b):
    return isinstance(a, str) and hmac.compare_digest(a.encode(), b.encode())


class WebUIServer:
    def __init__(self, settings, client, log):
        self.settings, self.client, self.log = settings, client, log
        self.runner = None
        self.sessions = {}
        self.bound_host = settings.cfg["webui"]["host"]

    @property
    def password(self):
        return self.settings.cfg["webui"]["password"]

    async def start(self):
        cfg = self.settings.cfg["webui"]
        host, port = cfg["host"], cfg["port"]
        if not self.password and host not in LOOPBACK:
            raise ValueError("没有控制台密码时只允许回环监听")
        app = web.Application(middlewares=[self.guard], client_max_size=262144)
        app.add_routes([web.get("/", self.index), web.post("/api/auth/verify", self.login),
                        web.post("/api/auth/logout", self.logout), web.get("/api/status", self.status),
                        web.get("/api/config/framework", self.status),
                        web.post("/api/config/framework", self.save),
                        web.post("/api/local/reveal-token", self.reveal_token),
                        web.post("/api/action/reconnect", self.reconnect)])
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, host, port).start()
        self.log.info("控制台 http://%s:%s", host, port)

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()

    @web.middleware
    async def guard(self, request, handler):
        if self.bound_host in LOOPBACK and request.url.host not in LOOPBACK:
            raise web.HTTPForbidden()
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if (origin and urlsplit(origin).netloc != request.host) or request.content_type != "application/json":
                raise web.HTTPForbidden()
        if self.password and request.path not in {"/", "/api/auth/verify"}:
            cookie = request.cookies.get(COOKIE, "")
            if self.sessions.get(cookie, 0) <= time.monotonic() and not same(
                    request.headers.get("Authorization"), "Bearer " + self.password):
                return web.json_response({"error": "请登录控制台"}, status=401)
        try:
            response = await handler(request)
        except (ValueError, TypeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, RuntimeError) as exc:
            self.log.error("设置写入失败 (%s)", type(exc).__name__)
            return web.json_response({"error": "无法保存，请检查配置文件或启动目录权限"}, status=500)
        response.headers.update({"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                 "X-Content-Type-Options": "nosniff"})
        return response

    async def index(self, request):
        return web.FileResponse(PAGE)

    async def login(self, request):
        body = await request.json()
        if not isinstance(body, dict) or not same(body.get("password"), self.password):
            return web.json_response({"error": "控制台密码不正确"}, status=401)
        key = secrets.token_urlsafe(32)
        self.sessions[key] = time.monotonic() + 86400
        if len(self.sessions) > 32:
            self.sessions.pop(next(iter(self.sessions)))
        response = web.json_response({"success": True})
        response.set_cookie(COOKIE, key, httponly=True, samesite="Strict", max_age=86400)
        return response

    async def logout(self, request):
        self.sessions.pop(request.cookies.get(COOKIE), None)
        response = web.json_response({"success": True})
        response.del_cookie(COOKIE)
        return response

    async def status(self, request):
        return web.json_response({"success": True, **self.settings.snapshot(self.client, self.log)})

    async def reveal_token(self, request):
        # Only an authenticated local browser session can request the saved value.
        if (request.remote not in {"127.0.0.1", "::1"} or request.url.host not in LOOPBACK
                or not self.password or self.sessions.get(request.cookies.get(COOKIE, ""), 0) <= time.monotonic()):
            raise web.HTTPForbidden(text="仅可在本机登录后查看已保存的令牌")
        return web.json_response({"token": self.settings.cfg["token"]})

    async def save(self, request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("格式错误")
        old = self.password
        reconnect = await self.settings.apply(body.get("patch"), body.get("revision"))
        if old != self.password:
            self.sessions.clear()
        self.log.info("已保存本机配置")
        if reconnect:
            await self.client.request_reconnect()
        return await self.status(request)

    async def reconnect(self, request):
        await self.client.request_reconnect()
        return web.json_response({"success": True})
