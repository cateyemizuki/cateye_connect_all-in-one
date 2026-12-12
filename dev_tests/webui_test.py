"""Local HTTP, real socket, both World bindings and remote edit boundaries."""
import asyncio
import copy
import importlib
import json
import os
import logging
import socket
import ssl
import sys
import tempfile
from pathlib import Path

from aiohttp import ClientSession, CookieJar, web

DESKTOP = Path(__file__).resolve().parents[1]
ROOT = DESKTOP.parent
sys.path[:0] = [str(ROOT), str(DESKTOP)]
from framework import autostart
from framework.config import DEFAULT_CONFIG, Settings, load_config
from framework.log import Logger
from framework.router import ApiRouter
from framework.webui.server import WebUIServer
from framework.ws_client import FrameworkClient, diagnosis

server = importlib.import_module("cateye_connect_all-in-one_on_maibot.ws_server")


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def until(predicate):
    async with asyncio.timeout(6):
        while not predicate():
            await asyncio.sleep(.03)


async def run(tmp):
    assert autostart.shortcut_path().is_relative_to(tmp)
    for err, code in [(socket.gaierror(), "dns"), (TimeoutError(), "timeout"),
                      (ssl.SSLCertVerificationError(), "certificate"), (ConnectionRefusedError(), "refused")]:
        assert diagnosis(err)[0] == code
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    addr = port()
    cfg.update(ws_url=f"ws://127.0.0.1:{addr}", token="invalid", reconnect_interval=1)
    cfg["webui"].update(port=port(), password="test-password")
    path = tmp / "config.json"
    path.write_text(json.dumps({**cfg, "screen_enabled": False, "remote_config": False}), encoding="utf8")
    cfg = load_config(path)
    assert not {"screen_enabled", "remote_config"} & cfg.keys()
    assert cfg["watchdog"] is True
    settings = Settings(cfg, path)
    events = asyncio.Queue()
    async def event(name, data):
        events.put_nowait((name, data))

    client = FrameworkClient(cfg, Logger())
    router = ApiRouter(client, settings, client._log)
    client.set_router(router)
    specs = json.loads((DESKTOP / "endpoints.example.json").read_text(encoding="utf-8"))
    for item in specs:
        item.update(port=port(), access_token="world-token")
    specs[1].update(shared_key="secret-key", console_port=port())
    async def native(request):
        data = (await request.json())["args"][0]
        assert data["access"] == "world-token"
        return web.json_response({"ok": True, "id": data["id"]})
    app = web.Application()
    app.router.add_post(specs[1]["path"], native)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", specs[1]["console_port"]).start()
    settings.bindings = specs
    settings.started_with = settings._listeners()
    await router.start()
    panel = WebUIServer(settings, client, client._log)
    await panel.start()
    hub = server.ConnectionHub(logging.getLogger("hub"), on_event=event)
    task = asyncio.create_task(client.run_forever())
    async def rpc(command, **args):
        return await hub.send_and_wait(server.protocol.make_request("test", command, args), 4)
    try:
        await until(lambda: client.state == "refused")
        await hub.start("127.0.0.1", addr, "correct-token", 25 * 1024 * 1024)
        await until(lambda: client.state == "auth")
        assert not client.connected and not hub.connected and not task.done()
        async with ClientSession(cookie_jar=CookieJar(unsafe=True)) as http:
            base = f"http://127.0.0.1:{cfg['webui']['port']}/api/"
            assert (await http.get(base + "status")).status == 401
            reveal = base + "local/reveal-token"
            assert (await http.post(reveal, json={})).status == 401
            assert (await http.post(reveal, json={}, headers={"Authorization":"Bearer test-password"})).status == 403
            assert (await http.post(base + "auth/verify", json={"password":"test-password"})).status == 200
            assert (await http.post(base + "config/framework", json={
                "revision": settings.revision, "patch":{"token":"correct-token"}})).status == 200
            await until(lambda: client.connected and client.rtt is not None)
            status = await (await http.get(base+"status")).text()
            assert not any(v in status for v in ("correct-token","test-password","world-token","secret-key"))
            old = (await rpc("settings.read"))["data"]["settings"]
            assert old["token_length"] == len("correct-token")
            assert old["ws_url"] == cfg["ws_url"] and "ca_file" in old and not old["insecure"]
            assert not {"token","password","webui","remote_config","screen_enabled"} & old.keys()
            assert "correct-token" not in json.dumps(old) and "test-password" not in json.dumps(old)
            assert (await http.post(reveal, json={},headers={"Origin":"https://other.invalid"})).status == 403
            visible = await http.post(reveal,json={})
            assert (await visible.json())["token"] == "correct-token" and visible.headers["Cache-Control"] == "no-store"
            assert old["webui_host"] == "127.0.0.1" and old["webui_port"] == cfg["webui"]["port"]
            assert old["password_length"] == len("test-password")
            assert old["endpoints"][1]["shared_key_length"] == len("secret-key")
            assert not any(x in json.dumps(old) for x in ("world-token","secret-key"))
            assert (await http.post(base+"config/framework", json={"revision":settings.revision,
                "patch":{"remote_config":False,"screen_enabled":False}})).status == 400
            async def update(p):
                return await rpc("settings.update", revision=old["revision"], patch=p)
            for key in ("token", "ws_url", "ca_file", "insecure", "password", "remote_config", "screen_enabled"):
                assert (await update({key: False if key in ("insecure","remote_config","screen_enabled") else "other"}))["error"]
            for key, value in {"endpoints":[], "webui_host":"example.org", "webui_port":8090, "webui_enabled":False}.items():
                assert (await update({key:value}))["error"]
            assert (await update({"watchdog":1}))["error"]
            assert (await update({"heartbeat_interval":2}))["error"]
            assert not (await update({"heartbeat_interval":7}))["error"]
            assert (await update({"heartbeat_interval":8}))["error"]
            assert json.loads(settings.path.read_text(encoding="utf-8"))["heartbeat_interval"] == 7
            old = (await rpc("settings.read"))["data"]["settings"]
            assert not (await update({"autostart":True, "watchdog":False}))["error"]
            assert autostart.shortcut_path().is_relative_to(tmp) and autostart.is_enabled()
            old = (await rpc("settings.read"))["data"]["settings"]
            assert old["autostart"] and not old["watchdog"] and not load_config(path)["watchdog"]
            assert not (await update({"autostart":False,"watchdog":True}))["error"]
            assert not autostart.is_enabled() and load_config(path)["watchdog"]
            assert not (await rpc("system.status"))["error"]
            for item in specs:
                url = f"http://127.0.0.1:{item['port']}/v1/{item['operations'][0]}"
                assert (await http.post(url, json={})).status==401
                pending = asyncio.create_task(http.post(url, json={"demo":1}, headers={"Authorization":"Bearer world-token"}))
                name, data = await asyncio.wait_for(events.get(),3)
                assert name == item["event"] and data["args"] == {"demo":1}
                if "shared_key" in item:
                    assert (await rpc(item["reply"], key="wrong"))["error"]
                    assert (await rpc(item["invoke"], key="secret-key",id="abc",name="test",args={}))["data"]["id"]=="abc"
                assert not (await rpc(item["reply"], key=data.get("key"), id=data["id"],result={"ok":True}))["error"]
                assert await (await pending).json()=={"ok":True}
            await hub.stop()
            await until(lambda: not client.connected)
            await hub.start("127.0.0.1",addr,"correct-token",25*1024*1024)
            await until(lambda: client.connected)
            assert not (await rpc("system.status"))["error"]
            await http.post(base+"auth/logout",json={})
            assert (await http.get(base+"status")).status==401
        print("PASS diagnostics, live edits, secrets, two World routes, native callback, reconnection")
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        await router.stop()
        await hub.stop()
        await panel.stop()
        await runner.cleanup()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        from unittest.mock import patch
        with patch.dict(os.environ, {"APPDATA":tmp}):
            asyncio.run(run(Path(tmp)))
