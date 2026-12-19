"""Built-in sub-15ms local reactive engine for color triggers and timed macros."""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any, Callable

import mss

VK_ESCAPE = 0x1B

_ACTIVE_STOPS: list[threading.Event] = []
_LOCK = threading.Lock()


def _esc_pressed() -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)


def _rgb_match(
    r: int,
    g: int,
    b: int,
    target_rgb: tuple[int, int, int],
    tol: int,
) -> bool:
    tr, tg, tb = target_rgb
    return abs(r - tr) <= tol and abs(g - tg) <= tol and abs(b - tb) <= tol


def wait_pixel_color(
    x: int,
    y: int,
    target_rgb: tuple[int, int, int],
    tol: int = 25,
    timeout_s: float = 5.0,
    poll_s: float = 0.004,
) -> bool:
    """Poll a 1x1 pixel via MSS until it matches target_rgb within tol (~200 Hz)."""
    mon = {"left": int(x), "top": int(y), "width": 1, "height": 1}
    deadline = time.monotonic() + max(0.0, timeout_s)
    with mss.MSS() as sct:
        while time.monotonic() < deadline:
            if _esc_pressed():
                return False
            buf = sct.grab(mon).bgra
            b, g, r = buf[0], buf[1], buf[2]
            if _rgb_match(r, g, b, target_rgb, tol):
                return True
            if poll_s > 0:
                time.sleep(poll_s)
    return False


def watch_region_trigger(
    rect: tuple[int, int, int, int],
    target_rgb: tuple[int, int, int],
    tol: int,
    on_trigger_cmd: str,
    controller: Any,
    displays_info: dict[str, Any],
    max_seconds: float = 30.0,
    poll_s: float = 0.006,
    repeat: bool = False,
) -> threading.Event:
    """Watch a screen rectangle in a background thread and run an explicit command on match."""
    from command_parser import execute_line

    left, top, width, height = rect
    mon = {"left": int(left), "top": int(top), "width": max(1, int(width)), "height": max(1, int(height))}
    stop_event = threading.Event()
    with _LOCK:
        _ACTIVE_STOPS.append(stop_event)

    def _loop() -> None:
        deadline = time.monotonic() + max(0.1, max_seconds)
        stride_step = 4 if (mon["width"] * mon["height"] > 400) else 1
        try:
            with mss.MSS() as sct:
                while not stop_event.is_set() and time.monotonic() < deadline:
                    if _esc_pressed():
                        break
                    shot = sct.grab(mon)
                    buf = shot.bgra
                    matched = False
                    total_pixels = shot.width * shot.height
                    for p in range(0, total_pixels, stride_step):
                        idx = p * 4
                        if _rgb_match(buf[idx + 2], buf[idx + 1], buf[idx], target_rgb, tol):
                            matched = True
                            break
                    if matched:
                        execute_line(on_trigger_cmd, controller, displays_info)
                        if not repeat:
                            break
                        time.sleep(0.05)
                    elif poll_s > 0:
                        time.sleep(poll_s)
        finally:
            stop_event.set()
            with _LOCK:
                if stop_event in _ACTIVE_STOPS:
                    _ACTIVE_STOPS.remove(stop_event)

    threading.Thread(target=_loop, daemon=True).start()
    return stop_event


def run_macro(steps: list[tuple[float, Callable[[Any], None]]], controller: Any) -> None:
    """Execute a millisecond-accurate sequence of (delay_ms, action_fn) steps."""
    for delay_ms, fn in steps:
        if _esc_pressed():
            return
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
        fn(controller)


def stop_all() -> int:
    """Stop all active reactive watchers."""
    with _LOCK:
        stops = list(_ACTIVE_STOPS)
        _ACTIVE_STOPS.clear()
    for ev in stops:
        ev.set()
    return len(stops)
