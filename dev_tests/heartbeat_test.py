"""Verify automatic recovery when an authenticated peer stops replying to Ping."""
import asyncio
import copy
import json
import sys
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from framework.config import DEFAULT_CONFIG, Settings
from framework.log import Logger
from framework.router import ApiRouter
from framework.ws_client import FrameworkClient


async def run():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    log = Logger()
    client = FrameworkClient(cfg, log)
    router = ApiRouter(client, Settings(cfg), log)
    client.set_router(router)
    await router.start([])
    accepted = 0
    finish = asyncio.Event()

    async def peer(ws):
        nonlocal accepted
        await ws.recv()
        accepted += 1
        if accepted == 1:
            ws.transport.pause_reading()
        await ws.send(json.dumps({"type":"auth_ok","server":"loopback","version":2}))
        try:
            await finish.wait()
        finally:
            ws.transport.resume_reading()

    async with websockets.serve(peer, "127.0.0.1", 0, ping_interval=None, close_timeout=1) as server:
        port = server.sockets[0].getsockname()[1]
        cfg.update(ws_url=f"ws://127.0.0.1:{port}", token="loopback", reconnect_interval=1)
        task = asyncio.create_task(client.run_forever())
        try:
            async with asyncio.timeout(25):
                while accepted < 2 or not client.connected or client.rtt is None:
                    await asyncio.sleep(.05)
            assert any(x["message"].startswith("heartbeat") for x in log.entries)
            print("PASS unanswered Ping, automatic reconnection, measured new heartbeat")
        finally:
            finish.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await router.stop()


if __name__ == "__main__":
    asyncio.run(run())
