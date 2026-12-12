"""Desktop settings. Both panels use the same validation and write path."""
from __future__ import annotations

import asyncio
import copy
import json
import re
import os
import secrets
import shutil
import threading
from pathlib import Path
from urllib.parse import urlsplit

from . import autostart
from .bindings import binding_view, parse_bindings

CLIENT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = CLIENT_ROOT / "config.json"
DEFAULT_CONFIG = {
    "version": 2, "ws_url": "", "token": "", "ws_tls": {"ca_file": "", "insecure": False},
    "reconnect_interval": 5, "auth_timeout": 10, "heartbeat_interval": 15,
    "autostart": False, "watchdog": True, "max_payload_mb": 20,
    "webui": {"enabled": True, "host": "127.0.0.1", "port": 8766},
}
LIMITS = {"reconnect_interval": (1, 120), "auth_timeout": (3, 60),
          "heartbeat_interval": (5, 60), "max_payload_mb": (1, 64)}
SHARED_SWITCHES = {"autostart", "watchdog"}
LOCAL_FIELDS = {"ws_url", "token", "ca_file", "password", "insecure",
                "webui_enabled", "webui_host", "webui_port", "endpoints"}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def normalize_url(raw):
    raw = raw.strip()
    if not raw:
        raise ValueError("请填写服务端地址与端口")
    if "://" not in raw:
        raw = "wss://" + raw
    try:
        url = urlsplit(raw)
        port = url.port
    except ValueError:
        raise ValueError("端口应为 1 到 65535，IPv6 地址请加方括号") from None
    if (url.scheme not in {"ws", "wss"} or not url.hostname or url.username is not None
            or url.query or url.fragment or any(ch.isspace() for ch in raw)
            or "\\" in raw or url.netloc.endswith(":") or port == 0):
        raise ValueError("请填写 ws:// 或 wss:// 地址，令牌须单独填写")
    if url.hostname in {"0.0.0.0", "::"}:
        raise ValueError("请填写服务端实际 IP 或域名，不能使用监听通配地址")
    return raw


def save_config(cfg, path=None):
    path = path or CONFIG_FILE
    temp = path.with_suffix(".json.tmp")
    try:
        temp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if path.exists():
            shutil.copy2(path, path.with_suffix(".json.bak"))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_config(path=None):
    path = path or CONFIG_FILE
    raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    for k, value in raw.items():
        if k in ("webui", "ws_tls"):
            cfg[k].update(value)
        elif k not in {"plugins_dir", "remote_config", "screen_enabled"}:
            cfg[k] = value
    cfg["version"] = 2
    if "password" not in cfg["webui"]:
        cfg["webui"]["password"] = secrets.token_urlsafe(15)
        print("本地控制台初始密码（可在 config.json 的 webui.password 查看）", cfg["webui"]["password"], flush=True)
    if cfg != raw:
        save_config(cfg, path)
    return cfg


class Settings:
    def __init__(self, cfg, path=None):
        self.cfg = cfg
        self.path = path or CONFIG_FILE
        self.revision = secrets.token_hex(8)
        self._writes = threading.Lock()
        self.endpoint_path = self.path.with_name("endpoints.json")
        self.bindings = (json.loads(self.endpoint_path.read_text(encoding="utf-8-sig"))
                         if self.endpoint_path.is_file() else [])
        self.started_with = self._listeners()

    def _listeners(self):
        ui = self.cfg["webui"]
        return ui["host"], ui["port"], ui["enabled"], self.bindings

    def snapshot(self, client, log):
        # Never forward request arguments, response bodies, or authentication headers.
        secrets_to_mask = [self.cfg["token"], self.cfg["webui"]["password"]]
        for item in self.bindings:
            secrets_to_mask.extend((item.get("access_token"), item.get("shared_key")))
        rows = []
        for row in list(log.entries)[-40:]:
            text = row["message"]
            for secret in secrets_to_mask:
                if secret:
                    text = text.replace(secret, "••••")
            rows.append({**row, "message": text[:512]})
        return {"settings": self.view(), "status": client.health(), "logs": rows}

    def view(self):
        # Both control panels get the same explicitly selected, non-secret fields.
        c = self.cfg
        result = {k: c[k] for k in set(LIMITS) | SHARED_SWITCHES}
        result.update(revision=self.revision, ws_url=c["ws_url"], token_length=len(c["token"]),
                      ca_file=c["ws_tls"]["ca_file"], insecure=c["ws_tls"]["insecure"])
        ui = c["webui"]
        result.update(webui_enabled=ui["enabled"], webui_host=ui["host"], webui_port=ui["port"],
                      password_length=len(ui["password"]), endpoints=binding_view(self.bindings),
                      restart_required=self.started_with != self._listeners())
        return result

    async def apply(self, patch, revision, remote=False):
        # Windows shortcut creation can take longer than a UI refresh.
        return await asyncio.to_thread(self._commit, patch, revision, remote)

    def _commit(self, patch, revision, remote):
        with self._writes:
            return self._apply_locked(patch, revision, remote)

    def _apply_locked(self, patch, revision, remote):
        if revision != self.revision:
            raise ValueError("配置已变化，请刷新后再保存")
        allowed = set(LIMITS) | SHARED_SWITCHES
        if not remote:
            allowed |= LOCAL_FIELDS
        if not isinstance(patch, dict) or not patch or patch.keys() - allowed:
            raise ValueError("没有可保存的设置，或包含不允许修改的字段")
        cfg = copy.deepcopy(self.cfg)
        for k, v in patch.items():
            if k == "endpoints":
                continue
            if k == "webui_enabled" and type(v) is bool:
                cfg["webui"]["enabled"] = v
            elif k == "webui_host":
                if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.:%-]{1,253}", v.strip()):
                    raise ValueError("请填写控制台监听地址，不需要协议或端口")
                cfg["webui"]["host"] = v.strip()
            elif k == "webui_port":
                if type(v) is not int or not 1 <= v <= 65535:
                    raise ValueError("控制台端口需要 1 到 65535 的整数")
                cfg["webui"]["port"] = v
            elif k == "webui_enabled":
                raise ValueError("控制台开关无效")
            elif k in LIMITS:
                lo, hi = LIMITS[k]
                if type(v) is not int or not lo <= v <= hi:
                    raise ValueError(f"{k} 需要 {lo} 到 {hi} 之间的整数")
                cfg[k] = v
            elif k in SHARED_SWITCHES or k == "insecure":
                if type(v) is not bool:
                    raise ValueError("开关值无效")
                (cfg["ws_tls"] if k == "insecure" else cfg)[k] = v
            elif not isinstance(v, str) or len(v) > 4096:
                raise ValueError("文本字段无效")
            elif k == "ws_url":
                cfg[k] = normalize_url(v) if v.strip() else ""
            elif k == "ca_file":
                if v and not Path(v).is_file():
                    raise ValueError("找不到 CA 证书文件，请检查路径")
                cfg["ws_tls"][k] = v
            elif k == "password" and v:
                if len(v) < 8:
                    raise ValueError("控制台新密码至少需要 8 个字符")
                cfg["webui"]["password"] = v
            elif k == "token" and v:
                cfg[k] = v
        ui = cfg["webui"]
        if ui["host"] not in LOOPBACK and not ui["password"]:
            raise ValueError("控制台对外监听前请先设置登录密码")
        port = ui["port"] if ui["enabled"] else None
        bindings = self.bindings
        if "endpoints" in patch:
            bindings = parse_bindings(patch["endpoints"], self.bindings, port)
        elif "webui_port" in patch and any(b["port"] == port for b in bindings):
            raise ValueError("控制台端口与本机接口冲突")
        if cfg == self.cfg and bindings == self.bindings:
            return False
        reconnect = any(cfg[k] != self.cfg[k] for k in ("ws_url", "token", "ws_tls"))
        startup_changed = cfg["autostart"] != self.cfg["autostart"]
        if startup_changed:
            autostart.apply_desired(cfg["autostart"])
        try:
            if bindings != self.bindings:
                save_config(bindings, self.endpoint_path)
            if cfg != self.cfg:
                save_config(cfg, self.path)
        except OSError:
            if bindings != self.bindings and self.endpoint_path.exists():
                save_config(self.bindings, self.endpoint_path)
            if startup_changed:
                autostart.apply_desired(self.cfg["autostart"])
            raise
        self.bindings = bindings
        self.cfg.update(cfg)
        self.revision = secrets.token_hex(8)
        return reconnect
