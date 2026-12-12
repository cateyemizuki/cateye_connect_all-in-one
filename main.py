"""Run the desktop API worker under a local supervisor."""
import argparse
import json
import asyncio
import subprocess
import sys
import time
from datetime import datetime

from framework import FRAMEWORK_VERSION, autostart
from framework.config import CLIENT_ROOT, CONFIG_FILE, Settings, load_config
from framework.log import Logger
from framework.router import ApiRouter
from framework.webui.server import WebUIServer
from framework.ws_client import FrameworkClient


async def run(cfg, log):
    settings = Settings(cfg)
    client = FrameworkClient(cfg, log)
    router = ApiRouter(client, settings, log)
    client.set_router(router)
    panel = WebUIServer(settings, client, log)
    try:
        if cfg["webui"]["enabled"]:
            await panel.start()
        await router.start()
        await client.run_forever()
    finally:
        await panel.stop()
        await router.stop()


def worker(args):
    cfg = load_config()
    if args.ws:
        cfg["ws_url"] = args.ws
    if args.token:
        cfg["token"] = args.token
    log = Logger()
    log.info("Cateye Connect v%s · 本机 API", FRAMEWORK_VERSION)
    if cfg["autostart"] and not autostart.is_enabled():
        try:
            autostart.install()
        except (OSError, RuntimeError) as exc:
            log.warn("登录启动快捷方式创建失败 (%s)", type(exc).__name__)
    try:
        asyncio.run(run(cfg, log))
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        if exc.errno in (48, 98, 10048):
            print("控制台端口已占用，请检查是否已运行客户端。", flush=True)
            return 78
        raise
    return 0


def restart_enabled():
    # The worker can update this while the supervisor is waiting on child.wait().
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig")).get("watchdog", True)
    except (OSError, ValueError) as exc:
        print("无法读取进程守护设置，停止重启", type(exc).__name__, flush=True)
        return False


def supervise(argv):
    delay = 2
    while True:
        started = time.monotonic()
        child = subprocess.Popen([sys.executable, "-B", str(CLIENT_ROOT / "main.py"), "--worker", *argv],
                                 cwd=CLIENT_ROOT)
        try:
            code = child.wait()
            if code in (0, 78, 3221225786, -1073741510) or not restart_enabled():
                return code
            if time.monotonic() - started > 60:
                delay = 2
            notice = f"{datetime.now():%Y-%m-%d %H:%M:%S} 进程异常退出 ({code})，{delay} 秒后自动恢复"
            print(notice, flush=True)
            try:
                with (CLIENT_ROOT / "watchdog.log").open("a", encoding="utf-8") as stream:
                    stream.write(notice + "\n")
            except OSError as exc:
                print("守护日志无法写入", type(exc).__name__, flush=True)
            time.sleep(delay)
            delay = min(60, delay * 2)
        except KeyboardInterrupt:
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait()
            return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cateye Connect")
    parser.add_argument("--ws")
    parser.add_argument("--token")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.exit(worker(args) if args.worker else supervise(sys.argv[1:]))
