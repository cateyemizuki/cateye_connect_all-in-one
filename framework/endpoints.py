"""Authenticated loopback endpoints. Bindings are local data, never remote URLs."""
import asyncio
import hmac
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, web



def same(a, b):
    return isinstance(a, str) and hmac.compare_digest(a.encode(), b.encode())


class Endpoint:
    def __init__(self, spec, client):
        self.spec = spec
        self.client = client
        self.pending = {}
        self.runner = None

    async def start(self):
        s = self.spec
        if not s["access_token"] or ("shared_key" in s and not s["shared_key"]):
            raise ValueError("未配置接口凭据")
        app = web.Application(client_max_size=s.get("body_limit", 16384))
        app.router.add_post("/v1/{operation}", self.receive)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", s["port"]).start()

    def disconnected(self):
        for future in self.pending.values():
            if not future.done():
                future.set_result({"ok": False, "error": "bridge_offline"})

    async def stop(self):
        self.disconnected()
        if self.runner:
            await self.runner.cleanup()

    async def receive(self, request):
        s = self.spec
        if not same(request.headers.get("Authorization"), "Bearer " + s["access_token"]):
            raise web.HTTPUnauthorized()
        operation = request.match_info["operation"]
        if operation not in s["operations"]:
            raise web.HTTPNotFound()
        try:
            args = await request.json()
        except ValueError:
            raise web.HTTPBadRequest() from None
        if not isinstance(args, dict):
            raise web.HTTPBadRequest()
        if not self.client.connected or not self.client.secure_or_loopback:
            return web.json_response({"ok": False, "error": "bridge_offline"})
        if len(self.pending) >= 16:
            return web.json_response({"ok": False, "error": "bridge_busy"})
        rid = uuid4().hex
        future = self.pending[rid] = asyncio.get_running_loop().create_future()
        data = {"id": rid, s.get("field", "operation"): operation, "args": args}
        if s.get("shared_key"):
            data["key"] = s["shared_key"]
        try:
            if not await self.client.emit_event(s["event"], data):
                return web.json_response({"ok": False, "error": "bridge_offline"})
            return web.json_response(await asyncio.wait_for(future, s.get("timeout", 15)))
        except TimeoutError:
            return web.json_response({"ok": False, "error": "bridge_timeout"})
        finally:
            self.pending.pop(rid, None)

    async def dispatch(self, command, args):
        s = self.spec
        if not self.client.secure_or_loopback:
            return {"error": "此接口需要已验证的 WSS 或本机连接"}
        if s.get("shared_key") and not same(args.get("key"), s["shared_key"]):
            return {"error": "接口鉴权失败"}
        if command == s["reply"]:
            rid = args.get("id")
            f = self.pending.get(rid) if isinstance(rid, str) else None
            if not f or f.done() or not isinstance(args.get("result"), dict):
                return {"error": "请求已结束或回执无效"}
            f.set_result(args["result"])
            return {"result": "accepted"}
        # The local binding fixes the World panel and credentials. No arbitrary HTTP proxy.
        url = f"http://127.0.0.1:{int(s['console_port'])}{s['path']}"
        payload = {"args": [{"id": args.get("id"), "name": args.get("name"),
                             "arguments": args.get("args"), "access": s["access_token"]}]}
        try:
            async with ClientSession(timeout=ClientTimeout(total=33)) as session:
                async with session.post(url, json=payload, allow_redirects=False) as response:
                    if response.status != 200:
                        return {"error": "本机 World 接口暂不可用"}
                    return {"data": await response.json()}
        except (ClientError, TimeoutError, ValueError):
            return {"error": "本机执行回执暂不可用，请勿自动重发"}
