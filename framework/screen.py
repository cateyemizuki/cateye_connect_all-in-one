"""Desktop capture primitive. No chat or authorization policy."""
from __future__ import annotations

import base64
import ctypes
import json
import math
import struct
from io import BytesIO
from typing import Optional

try:
    from PIL import Image, ImageGrab, ImageFilter
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# GetMonitorInfoW 的 dwFlags：主屏标志位
_MONITOR_PRIMARY_FLAG = 0x00000001


def _enum_monitors() -> list[dict]:
    """枚举显示器，返回 [{"primary","left","top","width","height"}]（主屏在前）。

    枚举失败时兜底把主屏当唯一一块屏（退化成单屏行为，不至于完全不可用）。
    """
    user32 = ctypes.windll.user32
    # Pillow 抓屏内部也会声明 DPI aware；这里提前声明，保证枚举/抓取坐标是物理像素
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", RECT),
                    ("rcWork", RECT), ("dwFlags", ctypes.c_uint32)]

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(RECT), ctypes.c_double
    )

    monitors: list[dict] = []

    def _on_monitor(hmonitor, _hdc, _lprc, _data) -> int:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            rc = info.rcMonitor
            monitors.append({
                "primary": bool(info.dwFlags & _MONITOR_PRIMARY_FLAG),
                "left": int(rc.left), "top": int(rc.top),
                "width": int(rc.right - rc.left), "height": int(rc.bottom - rc.top),
            })
        return 1

    try:
        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_on_monitor), 0)
    except Exception:
        monitors = []

    if monitors:
        # 主屏排第一；其余按屏幕左上角（x, y）稳定排序
        monitors.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))
        return monitors
    return [{
        "primary": True, "left": 0, "top": 0,
        "width": int(user32.GetSystemMetrics(0)), "height": int(user32.GetSystemMetrics(1)),
    }]


def _grab_screen(mon: dict):
    """抓取单块屏幕（虚拟屏坐标，含负坐标区），返回 PIL Image 或 None。"""
    try:
        return ImageGrab.grab(
            bbox=(mon["left"], mon["top"], mon["left"] + mon["width"], mon["top"] + mon["height"]),
            all_screens=True,
        )
    except Exception:
        return None


def _png_size(image_b64: str) -> tuple[Optional[int], Optional[int]]:
    """从 base64 PNG 的 IHDR 读宽高（不整图解码）；解析失败返回 (None, None)。"""
    try:
        raw = base64.b64decode(image_b64[:64], validate=False)
    except Exception:
        return None, None
    if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", raw[16:24])
        return int(width), int(height)
    return None, None


def _encode_png(img, blur_radius: int) -> str:
    if blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _response_size(result: str, data: dict, call_id: str = "") -> int:
    """真实线上字节数：主屏兼容副本、完整 JSON 和 UTF-8 一起计入。"""
    return len(json.dumps({"type": "response", "call_id": call_id, "result": result,
                           "error": "", "data": data}, ensure_ascii=False).encode("utf-8"))


def _positive_limit(value: float, default: float) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else default
    except (TypeError, ValueError):
        return default


def take_screenshots(
    blur_radius: int = 0, max_payload_mb: float = 0, hub_max_frame_mb: float = 0,
    *, call_id: str = "",
) -> tuple[str, dict]:
    """逐屏抓取全部显示器。

    Args:
        blur_radius: 高斯模糊半径（0=不模糊）。
        max_payload_mb: 本地负载上限（MB），>0 时超限降级为只回传主屏图像。
        hub_max_frame_mb: 服务端（hub）WS 帧上限（MB），>0 时与本地上限取更小者；
            0=旧服务端未通告，按协议 v2 历史默认 10MB 对待（避免超帧被断连）。

    Returns:
        ``(主屏截图 base64, data)``；``data`` 含 ``screens``（每屏一项，主屏在
        第 0 位，含 index/primary/left/top/width/height/image_base64）与
        ``screen_count``；主屏抓取失败时回退第一块成功的屏并置 ``notice``。
    """
    hub_cap = _positive_limit(hub_max_frame_mb, 10.0)
    cap_mb = min(_positive_limit(max_payload_mb, hub_cap), hub_cap)
    cap_bytes = max(0, int(cap_mb * 1024 * 1024) - 4096)

    notice = ""
    screens: list[dict] = []
    if HAS_PIL:
        for index, mon in enumerate(_enum_monitors()):
            img = _grab_screen(mon)
            if img is None:
                continue
            try:
                image_b64 = _encode_png(img, blur_radius)
            except Exception:
                continue
            screens.append({
                "index": index,
                "primary": bool(mon["primary"]),
                "left": mon["left"], "top": mon["top"],
                "width": mon["width"], "height": mon["height"],
                "image_base64": image_b64,
            })

    if not screens:
        return "", {"screens": [], "screen_count": 0}

    primary = next((s for s in screens if s["primary"]), None)
    if primary is None:
        # 主屏抓取失败：回退第一块成功的屏（对端拿到的仍是可用画面）
        primary = screens[0]
        primary["primary"] = True
        notice = "主屏抓取失败，已回退第一块可用屏幕"

    def data() -> dict:
        return {"screens": screens, "screen_count": len(screens),
                **({"notice": notice} if notice else {})}

    def fits() -> bool:
        return _response_size(primary["image_base64"], data(), call_id) <= cap_bytes

    if not fits():
        dropped = 0
        for screen in screens:
            if screen is not primary and screen["image_base64"]:
                screen["image_base64"] = ""
                dropped += 1
        if dropped:
            notice = (notice + "；" if notice else "") + "截图响应超限，已仅保留主屏图像（副屏保留元数据）"

    if not fits():
        # 主屏在兼容 result 和 screens 中各占一份；只删副屏仍可能超限。
        try:
            with Image.open(BytesIO(base64.b64decode(primary["image_base64"]))) as decoded:
                resized = decoded.convert("RGB")
            primary["original_width"], primary["original_height"] = resized.size
            notice = (notice + "；" if notice else "") + "主屏已缩小以适配传输上限"
            for _ in range(8):
                width, height = resized.size
                if min(width, height) <= 64:
                    break
                resized = resized.resize((max(1, int(width * .75)), max(1, int(height * .75))),
                                         Image.Resampling.LANCZOS)
                primary["image_base64"] = _encode_png(resized, 0)
                primary["width"], primary["height"] = resized.size
                if fits():
                    break
        except Exception:
            pass
    if not fits():
        # 不发送巨帧，不用无限放宽 WS 上限；保持连接供下次正常请求使用。
        for screen in screens:
            screen["image_base64"] = ""
        notice = "截图响应超过传输上限，本次未发送图像"
        return "", data()
    return primary["image_base64"], data()


# 供测试与诊断使用
def _screen_summary(data: dict) -> list[str]:
    """把 take_screenshots 的 data 转成人类可读摘要（诊断日志用）。"""
    lines = []
    for s in data.get("screens", []):
        size_kb = len(s.get("image_base64") or "") * 3 // 4 // 1024
        lines.append(
            f"屏{s['index']}{'(主)' if s['primary'] else ''} "
            f"{s['width']}x{s['height']}@({s['left']},{s['top']}) 约{size_kb}KB"
        )
    return lines


# re-export：给旧调用方/测试兜底（旧版仅单屏拼接）
def take_screenshot(blur_radius: int = 0) -> Optional[str]:
    """旧接口兼容：返回主屏截图 base64（等价于 take_screenshots 的首项）。"""
    result_b64, _ = take_screenshots(blur_radius)
    return result_b64 or None
