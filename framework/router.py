"""Local capabilities exposed to MaiBot. No local business code is imported."""
import asyncio

from .endpoints import Endpoint
from .screen import take_screenshots


class ApiRouter:
    def __init__(self, client, settings, log):
        self.client, self.settings, self.log = client, settings, log
        self.routes = {}
        self.endpoints = []
        self.fast = {"settings.read", "settings.update", "system.status"}

    async def start(self, bindings=None):
        for spec in self.settings.bindings if bindings is None else bindings:
            endpoint = Endpoint(spec, self.client)
            names = [spec["reply"]] + ([spec["invoke"]] if spec.get("invoke") else [])
            if set(names) & set(self.commands):
                raise ValueError("本机接口名称重复")
            try:
                await endpoint.start()
            except (OSError, ValueError) as exc:
                await endpoint.stop()
                self.log.error("本机接口 %s 启动失败，检查端口和凭据 (%s)", spec["name"], type(exc).__name__)
                continue
            self.endpoints.append(endpoint)
            self.routes.update(dict.fromkeys(names, endpoint))
            self.fast.add(spec["reply"])
            self.log.info("本机接口 %s 已就绪 · 127.0.0.1:%s", spec["name"], spec["port"])

    def disconnected(self):
        for endpoint in self.endpoints:
            endpoint.disconnected()

    async def stop(self):
        for endpoint in self.endpoints:
            await endpoint.stop()

    @property
    def commands(self):
        return ["system.status", "screenshot", "settings.read", "settings.update", *self.routes]

    @property
    def registry(self):
        # Protocol v2 keeps its registry shape for existing Hub installations.
        return [{"name": "desktop.api", "version": "2.0", "commands": self.commands}]

    async def dispatch(self, call_id, command, args, user_id=""):
        try:
            if not isinstance(args, dict):
                raise ValueError("API 参数需要是对象")
            response = await self._invoke(call_id, command, args)
        except ValueError as exc:
            response = {"error": str(exc)}
        except Exception as exc:
            self.log.error("本机 API 调用失败 (%s)", type(exc).__name__)
            response = {"error": "本机 API 执行失败，请查看本地日志"}
        return {"call_id": call_id, "result": "", "error": "", **response}

    async def _invoke(self, call_id, command, args):
        cfg = self.settings.cfg
        if command == "system.status":
            return {"data": self.client.health()}
        if command in ("settings.read", "settings.update"):
            if not self.client.secure_or_loopback:
                return {"error": "远程配置需要已验证的 WSS 或回环连接"}
            if command == "settings.update":
                await self.settings.apply(args.get("patch"), args.get("revision"), remote=True)
                self.log.info("已保存来自 MaiBot 控制台的设置")
            return {"data": self.settings.snapshot(self.client, self.log)}
        if command == "screenshot":
            blur = max(0, min(64, int(args.get("blur_radius", 5))))
            result, data = await asyncio.to_thread(
                take_screenshots, blur, max_payload_mb=cfg["max_payload_mb"],
                hub_max_frame_mb=self.client.hub_limits.get("max_frame_mb", 0), call_id=call_id)
            if not result:
                return {"error": data.get("notice") or "截图失败"}
            return {"result": result, "data": data}
        if command in self.routes:
            return await self.routes[command].dispatch(command, args)
        return {"error": "未知本地 API"}
