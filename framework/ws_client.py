"""Authenticated duplex WebSocket with actionable diagnostics and a live heartbeat."""
import asyncio
import json
import math
import socket
import ssl
import time
from urllib.parse import urlsplit

import websockets
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from . import FRAMEWORK_VERSION, protocol
from .config import LOOPBACK, normalize_url


def diagnosis(exc):
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "certificate", "证书校验失败，请核对域名、系统时间和 CA 文件"
    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return "certificate", "无法打开 CA 证书，请检查文件路径和权限"
    if isinstance(exc, ssl.SSLError):
        return "tls", "TLS 握手失败，请核对服务端的 WSS 开关和证书"
    if isinstance(exc, socket.gaierror):
        return "dns", "域名解析失败，请核对主机名和 DNS"
    if isinstance(exc, ConnectionRefusedError):
        return "refused", "目标拒绝连接，请检查端口、Hub 是否启动及监听地址"
    if isinstance(exc, TimeoutError):
        return "timeout", "连接超时，请检查网络、端口转发和防火墙。仅凭超时无法判断端口是否开放"
    if isinstance(exc, ConnectionClosed):
        return "lost", "连接中断，准备重新连接"
    if isinstance(exc, InvalidHandshake):
        return "handshake", "WebSocket 握手失败，请检查 WS/WSS、端口、路径和代理升级设置"
    if isinstance(exc, (ValueError, InvalidURI)):
        return "address", "地址格式无效，请检查主机、端口和协议"
    if isinstance(exc, OSError):
        return "network", "网络不可达或连接被重置，请检查路由和服务端状态"
    return "error", "连接异常，请检查客户端日志"


class FrameworkClient:
    def __init__(self, config, logger):
        self._config = config
        self._log = logger
        self._router = self._ws = None
        self._wake = asyncio.Event()
        self.hub_limits = {}
        self.state, self.detail = "starting", "正在准备连接"
        self._since = self._last = 0
        self._secure = False
        self.rtt = None
        self.attempts = 0

    def set_router(self, router):
        self._router = router

    @property
    def connected(self):
        return self._ws is not None

    @property
    def secure_or_loopback(self):
        return self.connected and self._secure

    def health(self):
        now = time.monotonic()
        return dict(connected=self.connected, state=self.state, message=self.detail,
                    rtt_ms=self.rtt, uptime=int(now - self._since) if self.connected else 0,
                    last_beat=int(now - self._last) if self._last else None,
                    attempts=self.attempts, version=FRAMEWORK_VERSION, secured=self.secure_or_loopback,
                    commands=self._router.commands if self._router else [])

    def _status(self, code, detail, warn=False):
        self.state, self.detail = code, detail
        (self._log.warn if warn else self._log.info)("%s · %s", code, detail)

    async def emit_event(self, event, data):
        if not self._ws:
            return False
        try:
            await self._ws.send(protocol.encode({"type": protocol.EVENT, "event": event, "data": data}))
            return True
        except ConnectionClosed:
            return False

    async def request_reconnect(self):
        self._wake.set()

    async def run_forever(self):
        while True:
            self._wake.clear()
            attempt = asyncio.create_task(self._connect())
            trigger = asyncio.create_task(self._wake.wait())
            try:
                await asyncio.wait((attempt, trigger), return_when=asyncio.FIRST_COMPLETED)
                if trigger.done():
                    continue
                retry = await attempt
                if retry:
                    try:
                        await asyncio.wait_for(trigger, self._config["reconnect_interval"])
                    except TimeoutError:
                        pass
                else:
                    await trigger
            finally:
                for t in (attempt, trigger):
                    t.cancel()
                await asyncio.gather(attempt, trigger, return_exceptions=True)

    async def _connect(self):
        cfg = self._config
        token = cfg.get("token")
        if not cfg.get("ws_url") or not token or token == "与统一连接插件配置中 ws_token 一致":
            self._status("setup", "请填写 Hub 地址与连接令牌，保存后自动连接")
            return False
        try:
            url = normalize_url(cfg["ws_url"])
            parsed = urlsplit(url)
            self.attempts += 1
            self._status("connecting", f"正在连接 {parsed.netloc}")
            ssl_ctx = build_ssl_context(cfg)
            trusted = (parsed.scheme == "wss" and not cfg["ws_tls"].get("insecure")) or (
                parsed.scheme == "ws" and parsed.hostname in LOOPBACK)
            async with websockets.connect(url, open_timeout=cfg["auth_timeout"], close_timeout=3,
                    ping_interval=None, max_size=25 * 1024 * 1024, ssl=ssl_ctx) as ws:
                result = await self._auth(ws, token)
                if result == "rejected":
                    self._status("auth", "端口已接通，Hub 拒绝令牌。请核对两端令牌后保存或重试", True)
                    return False
                if result != "ok":
                    self._status("protocol", "已接通但未收到有效的 Hub 鉴权响应，请核对端口和协议", True)
                    return True
                self._ws, self._secure = ws, trusted
                self._since = time.monotonic()
                self._status("online", "已通过 Hub 鉴权，正在监测双向通信" if trusted else "已连接，未验证的链路已禁用远程设置和转发")
                monitor = asyncio.create_task(self._watch(ws))
                try:
                    await self._receive(ws)
                finally:
                    monitor.cancel()
                    await asyncio.gather(monitor, return_exceptions=True)
                self._status("lost", "服务端已关闭连接，准备重连", True)
        except Exception as exc:
            if self.state != "heartbeat":
                code, reason = diagnosis(exc)
                self._status(code, reason, True)
                if code == "error":
                    self._log.error("异常类型 %s", type(exc).__name__)
                if code == "address":
                    return False
        finally:
            self._ws = self.rtt = None
            self._last = 0
            self._router.disconnected()
        return True

    async def _watch(self, ws):
        try:
            while True:
                started = time.perf_counter()
                async with asyncio.timeout(12):
                    pong = await ws.ping()
                    await pong
                self._last = time.monotonic()
                self.rtt = round((time.perf_counter() - started) * 1000, 2)
                await asyncio.sleep(self._config["heartbeat_interval"])
        except TimeoutError:
            self._status("heartbeat", "心跳 12 秒未响应，断开重连", True)
            await ws.close(code=4008, reason="heartbeat timeout")
        except ConnectionClosed:
            return

    async def _auth(self, ws, token: str) -> str:
        """鉴权：上报 token、协议版本与本地插件注册表。

        返回 "ok"（通过）/ "retry"（超时等瞬态故障，应重连）/ "rejected"（被拒，停止）。
        """
        await ws.send(
            protocol.encode(
                {
                    "type": protocol.AUTH,
                    "token": token,
                    "version": protocol.PROTOCOL_VERSION,
                    "client": f"{protocol.CLIENT_NAME}/{FRAMEWORK_VERSION}",
                    "plugins": self._router.registry if self._router else [],
                }
            )
        )
        try:
            timeout = float(self._config.get("auth_timeout", 10))
        except (TypeError, ValueError):
            timeout = 10.0
        try:
            resp = protocol.decode(await asyncio.wait_for(ws.recv(), timeout=timeout))
        except asyncio.TimeoutError:
            self._log.warn("鉴权超时（服务端 %s 秒未应答），将重试连接", timeout)
            return "retry"
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            self._log.warn("鉴权响应解析失败: %s，将重试连接", e)
            return "retry"
        if not isinstance(resp, dict):
            self._log.warn("鉴权响应格式异常，将重试连接")
            return "retry"
        if resp.get("type") == protocol.AUTH_OK:
            # 服务端通告的帧上限（旧服务端不带该字段则记 0 = 未知）
            try:
                self.hub_limits = {"max_frame_mb": float(resp.get("max_frame_mb") or 0)}
            except (TypeError, ValueError):
                self.hub_limits = {"max_frame_mb": 0.0}
            self._log.info("Hub 已接受本机 API 清单")
            return "ok"
        return "rejected" if resp.get("type") == protocol.AUTH_ERROR else "retry"

    async def _receive(self, ws) -> None:
        # Fast replies must be routable during a long desktop call.
        commands = asyncio.Queue(maxsize=32)
        async def run_commands():
            while True:
                frame = await commands.get()
                await self._respond(ws, frame)
        worker = asyncio.create_task(run_commands())
        worker.add_done_callback(lambda task: self._close_on_worker_error(ws, task))
        try:
            async for raw in ws:
                await self._handle_frame(ws, raw, commands)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    def _close_on_worker_error(self, ws, worker) -> None:
        if not worker.cancelled() and worker.exception() is not None:
            self._log.warn("命令处理停止: %s", type(worker.exception()).__name__)
            asyncio.create_task(ws.close())

    async def _handle_frame(self, ws, raw, commands=None) -> None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        raw = raw.strip()
        if not raw:
            return
        try:
            frame = protocol.decode(raw)
        except json.JSONDecodeError:
            self._log.warn("收到非 JSON 帧")
            return
        if not isinstance(frame, dict):
            return

        if not protocol.is_request(frame) or not isinstance(frame.get("command"), str):
            self._log.warn("收到未知帧类型")
            return
        if commands is None or frame.get("command") in self._router.fast:
            await self._respond(ws, frame)
        else:
            try:
                commands.put_nowait(frame)
            except asyncio.QueueFull:
                await ws.send(protocol.encode({
                    "type": protocol.RESPONSE, "call_id": str(frame.get("call_id", "")),
                    "result": "", "error": "本地命令队列已满",
                }))

    async def _respond(self, ws, frame) -> None:
        call_id = str(frame.get("call_id", ""))
        command = str(frame.get("command", ""))
        if command not in self._router.fast:
            self._log.info("收到: %s (call_id=%s)", command, call_id[:8])
        response = await self._router.dispatch(
            call_id, command, frame.get("args") or {}, str(frame.get("user_id", ""))
        )
        wire = protocol.encode({"type": protocol.RESPONSE, **response})
        try:
            limit_mb = float(self.hub_limits.get("max_frame_mb") or 10)
            if not math.isfinite(limit_mb) or limit_mb <= 0:
                limit_mb = 10.0
        except (TypeError, ValueError):
            limit_mb = 10.0
        wire_size = len(wire.encode("utf-8"))
        if wire_size > limit_mb * 1024 * 1024:
            self._log.warn("响应超过服务端上限，已取消大负载传输 (%s bytes, limit=%s MiB)", wire_size, limit_mb)
            response = {"call_id": call_id, "result": "", "error": "响应超过传输上限，本次未发送大负载"}
            wire = protocol.encode({"type": protocol.RESPONSE, **response})
        await ws.send(wire)
        err = response.get("error")
        if err and command not in self._router.fast:
            self._log.error("本机 API 未完成: %s", command)
        elif command not in self._router.fast:
            self._log.info("已回复: call_id=%s", call_id[:8])

def build_ssl_context(config: dict) -> ssl.SSLContext | None:
    """ws_url 为 wss:// 时构造 TLS 上下文，ws:// 返回 None。"""
    if not str(config.get("ws_url", "")).lower().startswith("wss://"):
        return None
    tls_cfg = config.get("ws_tls") or {}
    if tls_cfg.get("insecure"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context(cafile=tls_cfg.get("ca_file") or None)
