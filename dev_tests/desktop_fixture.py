"""Loopback only. Never load live config or bind production endpoints."""
import asyncio
import copy
import sys
from types import SimpleNamespace


async def connect(client_dir, port, token):
    sys.path.insert(0, str(client_dir))
    from framework.config import DEFAULT_CONFIG, Settings
    from framework.log import Logger
    from framework.router import ApiRouter
    from framework.ws_client import FrameworkClient
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(ws_url=f"ws://127.0.0.1:{port}", token=token)
    log = Logger()
    client = FrameworkClient(cfg, log)
    router = ApiRouter(client, Settings(cfg), log)
    client.set_router(router)
    await router.start([])
    runner = asyncio.create_task(client.run_forever())

    async def close():
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await router.stop()
    return SimpleNamespace(close=close)
