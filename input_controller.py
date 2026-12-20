"""Win32 display detection and mouse/keyboard input controller."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import time
from typing import Any

import mss

user32 = ctypes.windll.user32
shcore = ctypes.windll.shcore if hasattr(ctypes.windll, "shcore") else None

# DPI awareness constants
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
PROCESS_PER_MONITOR_DPI_AWARE = 2

# Monitor constants
MONITORINFOF_PRIMARY = 0x00000001

# SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

# Pointer-sized unsigned int for SendInput dwExtraInfo
ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


# Configure signatures
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HMONITOR,
    wintypes.HDC,
    ctypes.POINTER(RECT),
    wintypes.LPARAM,
)

# Virtual-key lookup table
VK_MAP: dict[str, int] = {
    "BACKSPACE": 0x08,
    "BS": 0x08,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "SHIFT": 0x10,
    "CTRL": 0x11,
    "CONTROL": 0x11,
    "ALT": 0x12,
    "PAUSE": 0x13,
    "CAPSLOCK": 0x14,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "SPACE": 0x20,
    "PGUP": 0x21,
    "PAGEUP": 0x21,
    "PGDN": 0x22,
    "PAGEDOWN": 0x22,
    "END": 0x23,
    "HOME": 0x24,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "PRINTSCREEN": 0x2C,
    "INSERT": 0x2D,
    "INS": 0x2D,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "WIN": 0x5B,
    "LWIN": 0x5B,
    "RWIN": 0x5C,
    "APPS": 0x5D,
}

# Add F1..F12
for _i in range(1, 13):
    VK_MAP[f"F{_i}"] = 0x6F + _i

# Extended keys requiring KEYEVENTF_EXTENDEDKEY
EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,  # PGUP, PGDN, END, HOME
    0x25, 0x26, 0x27, 0x28,  # Arrows
    0x2D, 0x2E,              # INS, DEL
    0x5B, 0x5C, 0x5D,        # LWIN, RWIN, APPS
}

_BUTTON_FLAGS: dict[str, tuple[int, int]] = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

_TOKEN_RE = re.compile(r"\{([^{}]+)\}")


def set_dpi_aware() -> str:
    """Enable per-monitor DPI awareness so pixel coordinates are exact."""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return "PER_MONITOR_AWARE_V2"
    except Exception:
        pass

    if shcore is not None:
        try:
            hr = shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
            if hr == 0:
                return "PER_MONITOR_DPI_AWARE"
        except Exception:
            pass

    try:
        if user32.SetProcessDPIAware():
            return "SYSTEM_DPI_AWARE"
    except Exception:
        pass

    return "UNCHANGED"


# Enable DPI awareness on import so geometry queries are accurate immediately.
DPI_MODE = set_dpi_aware()


def _get_primary_monitor_rect() -> tuple[int, int, int, int] | None:
    """Query Win32 EnumDisplayMonitors to locate the primary display rect."""
    primary_rect: list[tuple[int, int, int, int]] = []

    def _callback(hmonitor, _hdc, _lprect, _lparam) -> bool:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            if info.dwFlags & MONITORINFOF_PRIMARY:
                r = info.rcMonitor
                primary_rect.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
                return False
        return True

    cb = MONITORENUMPROC(_callback)
    user32.EnumDisplayMonitors(None, None, cb, 0)
    return primary_rect[0] if primary_rect else None


_DISPLAYS_CACHE: dict[str, Any] | None = None
_DISPLAYS_CACHE_TIME: float = 0.0
_DISPLAYS_CACHE_TTL: float = 3.0


def get_displays(force_refresh: bool = False) -> dict[str, Any]:
    """Return virtual desktop bounds and connected displays info (TTL-cached)."""
    global _DISPLAYS_CACHE, _DISPLAYS_CACHE_TIME
    now = time.monotonic()
    if (
        not force_refresh
        and _DISPLAYS_CACHE is not None
        and (now - _DISPLAYS_CACHE_TIME) < _DISPLAYS_CACHE_TTL
    ):
        return _DISPLAYS_CACHE

    primary_rect = _get_primary_monitor_rect()
    with mss.MSS() as sct:
        monitors = sct.monitors
        virt = monitors[0]
        virtual = {
            "left": int(virt["left"]),
            "top": int(virt["top"]),
            "width": int(virt["width"]),
            "height": int(virt["height"]),
        }
        displays: list[dict[str, Any]] = []
        for idx, m in enumerate(monitors[1:], start=1):
            left = int(m["left"])
            top = int(m["top"])
            width = int(m["width"])
            height = int(m["height"])
            is_primary = (
                (left, top, width, height) == primary_rect
                if primary_rect is not None
                else (left == 0 and top == 0)
            )
            displays.append(
                {
                    "index": idx,
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "right": left + width,
                    "bottom": top + height,
                    "is_primary": is_primary,
                }
            )
    result = {"virtual": virtual, "displays": displays}
    _DISPLAYS_CACHE = result
    _DISPLAYS_CACHE_TIME = now
    return result


def get_active_window_title() -> str:
    """Return the title of the current foreground window (or empty string on failure)."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def format_displays_table(displays_info: dict[str, Any], cursor: tuple[int, int] | None = None) -> str:
    """Format connected displays info into a readable text table."""
    virt = displays_info["virtual"]
    lines = [
        f"Virtual Desktop: {virt['width']}x{virt['height']} "
        f"(origin {virt['left']},{virt['top']}) [DPI: {DPI_MODE}]"
    ]
    for d in displays_info["displays"]:
        tag = " [PRIMARY]" if d["is_primary"] else ""
        lines.append(
            f"  D{d['index']}: {d['width']}x{d['height']}  "
            f"origin=({d['left']}, {d['top']})  "
            f"range=({d['left']}..{d['right'] - 1}, {d['top']}..{d['bottom'] - 1}){tag}"
        )
    if cursor is not None:
        lines.append(f"Cursor Position: {cursor[0]}:{cursor[1]}")
    return "\n".join(lines)


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        raise RuntimeError(f"SendInput sent {sent}/{len(inputs)} events (err={err})")


def _make_mouse_input(flags: int, mouse_data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(
        dx=0,
        dy=0,
        mouseData=ctypes.c_uint32(mouse_data).value,
        dwFlags=flags,
        time=0,
        dwExtraInfo=0,
    )
    return inp


def _make_vk_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, 0)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _make_unicode_input(code_unit: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _resolve_vk(key_name: str) -> int | None:
    upper = key_name.strip().upper()
    if upper in VK_MAP:
        return VK_MAP[upper]
    if len(upper) == 1 and ("A" <= upper <= "Z" or "0" <= upper <= "9"):
        return ord(upper)
    return None


_WEB_KEY_MAP: dict[str, str] = {
    "ARROWUP": "UP",
    "ARROWDOWN": "DOWN",
    "ARROWLEFT": "LEFT",
    "ARROWRIGHT": "RIGHT",
    "ENTER": "ENTER",
    "BACKSPACE": "BACKSPACE",
    "TAB": "TAB",
    "ESCAPE": "ESC",
    "DELETE": "DELETE",
    " ": "SPACE",
    "HOME": "HOME",
    "END": "END",
    "PAGEUP": "PGUP",
    "PAGEDOWN": "PGDN",
    "INSERT": "INSERT",
    "CONTROL": "CTRL",
    "ALT": "ALT",
    "SHIFT": "SHIFT",
    "META": "WIN",
    "CAPSLOCK": "CAPSLOCK",
}


class InputController:
    """Executes Win32 mouse and keyboard actions."""

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return (0, 0)
        return (int(pt.x), int(pt.y))

    def move(self, x: int, y: int) -> None:
        user32.SetCursorPos(int(x), int(y))

    def move_rel(self, dx: int, dy: int, steps: int = 1, step_ms: int = 4) -> None:
        """Send relative raw mouse motion (for 3D FPS camera look)."""
        n = max(1, int(steps))
        rem_x, rem_y = int(dx), int(dy)
        for i in range(1, n + 1):
            step_x = round(rem_x / (n - i + 1))
            step_y = round(rem_y / (n - i + 1))
            rem_x -= step_x
            rem_y -= step_y
            inp = INPUT()
            inp.type = INPUT_MOUSE
            inp.union.mi = MOUSEINPUT(
                dx=step_x,
                dy=step_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE,
                time=0,
                dwExtraInfo=0,
            )
            _send_inputs([inp])
            if i < n and step_ms > 0:
                time.sleep(step_ms / 1000.0)

    def hold_key(self, key: str, hold_ms: int = 300) -> None:
        """Hold a key down for hold_ms (for FPS movement like W/A/S/D)."""
        vk = _resolve_vk(key)
        if vk is None:
            raise ValueError(f"Unknown key: {key!r}")
        _send_inputs([_make_vk_input(vk, key_up=False)])
        try:
            time.sleep(max(0, int(hold_ms)) / 1000.0)
        finally:
            _send_inputs([_make_vk_input(vk, key_up=True)])

    def mouse_down(self, button: str = "left", x: int | None = None, y: int | None = None) -> None:
        btn = button.lower()
        if btn not in _BUTTON_FLAGS:
            raise ValueError(f"Unknown mouse button: {button!r}")
        if x is not None and y is not None:
            self.move(x, y)
        _send_inputs([_make_mouse_input(_BUTTON_FLAGS[btn][0])])

    def mouse_up(self, button: str = "left", x: int | None = None, y: int | None = None) -> None:
        btn = button.lower()
        if btn not in _BUTTON_FLAGS:
            raise ValueError(f"Unknown mouse button: {button!r}")
        if x is not None and y is not None:
            self.move(x, y)
        _send_inputs([_make_mouse_input(_BUTTON_FLAGS[btn][1])])

    def send_web_key(
        self,
        key: str,
        action: str = "tap",
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
    ) -> None:
        """Forward a browser KeyboardEvent key name as a real Win32 key event."""
        if not key:
            return
        act = action.lower()
        mapped = _WEB_KEY_MAP.get(key.upper(), key.upper())

        # Single printable character
        if len(key) == 1 and key.upper() != " ":
            if action == "tap" and (ctrl or alt) and _resolve_vk(key) is not None:
                parts = []
                if ctrl:
                    parts.append("ctrl")
                if alt:
                    parts.append("alt")
                if shift:
                    parts.append("shift")
                parts.append(key)
                self.press_combo("+".join(parts))
                return

            raw = key.encode("utf-16-le")
            units = [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]
            if act == "down":
                _send_inputs([_make_unicode_input(u, key_up=False) for u in units])
            elif act == "up":
                _send_inputs([_make_unicode_input(u, key_up=True) for u in units])
            else:
                events: list[INPUT] = []
                for u in units:
                    events.append(_make_unicode_input(u, key_up=False))
                    events.append(_make_unicode_input(u, key_up=True))
                _send_inputs(events)
            return

        vk = _resolve_vk(mapped)
        if vk is None:
            return
        if act == "down":
            _send_inputs([_make_vk_input(vk, key_up=False)])
        elif act == "up":
            _send_inputs([_make_vk_input(vk, key_up=True)])
        else:
            _send_inputs([_make_vk_input(vk, key_up=False)])
            time.sleep(0.004)
            _send_inputs([_make_vk_input(vk, key_up=True)])

    def click(
        self,
        button: str,
        count: int = 1,
        long_press: bool = False,
        hold_ms: int = 600,
        interval_ms: int = 30,
        hold_tap_ms: int = 4,
    ) -> None:
        btn = button.lower()
        if btn not in _BUTTON_FLAGS:
            raise ValueError(f"Unknown mouse button: {button!r}")
        down_flag, up_flag = _BUTTON_FLAGS[btn]

        if long_press:
            _send_inputs([_make_mouse_input(down_flag)])
            time.sleep(max(0, hold_ms) / 1000.0)
            _send_inputs([_make_mouse_input(up_flag)])
            return

        total = max(1, int(count))
        tap_s = max(0, hold_tap_ms) / 1000.0
        for i in range(total):
            _send_inputs([_make_mouse_input(down_flag)])
            if tap_s > 0:
                time.sleep(tap_s)
            _send_inputs([_make_mouse_input(up_flag)])
            if i < total - 1 and interval_ms > 0:
                time.sleep(interval_ms / 1000.0)

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        button: str = "left",
        duration_ms: int = 120,
    ) -> None:
        btn = button.lower()
        if btn not in _BUTTON_FLAGS:
            raise ValueError(f"Unknown mouse button: {button!r}")
        down_flag, up_flag = _BUTTON_FLAGS[btn]

        steps = 12
        step_delay = max(1, duration_ms) / 1000.0 / steps
        self.move(x1, y1)
        time.sleep(0.008)
        _send_inputs([_make_mouse_input(down_flag)])
        try:
            for i in range(1, steps + 1):
                t = i / steps
                cx = round(x1 + (x2 - x1) * t)
                cy = round(y1 + (y2 - y1) * t)
                self.move(cx, cy)
                time.sleep(step_delay)
        finally:
            _send_inputs([_make_mouse_input(up_flag)])

    def scroll(self, delta: int) -> None:
        _send_inputs([_make_mouse_input(MOUSEEVENTF_WHEEL, mouse_data=int(delta) * WHEEL_DELTA)])

    def press_combo(self, combo: str, hold_ms: int = 4) -> None:
        parts = [p.strip() for p in combo.split("+") if p.strip()]
        if not parts:
            raise ValueError("Empty key combo")
        vks: list[int] = []
        for part in parts:
            vk = _resolve_vk(part)
            if vk is None:
                raise ValueError(f"Unknown key in combo: {part!r}")
            vks.append(vk)

        _send_inputs([_make_vk_input(vk, key_up=False) for vk in vks])
        if hold_ms > 0:
            time.sleep(hold_ms / 1000.0)
        _send_inputs([_make_vk_input(vk, key_up=True) for vk in reversed(vks)])

    def _type_unicode(self, text: str) -> None:
        if not text:
            return
        # Encode as UTF-16LE to handle surrogate pairs cleanly for code points > 0xFFFF
        raw = text.encode("utf-16-le")
        events: list[INPUT] = []
        for i in range(0, len(raw), 2):
            code_unit = int.from_bytes(raw[i : i + 2], "little")
            events.append(_make_unicode_input(code_unit, key_up=False))
            events.append(_make_unicode_input(code_unit, key_up=True))
        _send_inputs(events)

    def type_text(self, text: str) -> None:
        pos = 0
        for match in _TOKEN_RE.finditer(text):
            if match.start() > pos:
                self._type_unicode(text[pos : match.start()])
            token = match.group(1).strip()
            parts = [p.strip() for p in token.split("+") if p.strip()]
            if parts and all(_resolve_vk(p) is not None for p in parts):
                if len(parts) == 1:
                    vk = _resolve_vk(parts[0])
                    assert vk is not None
                    _send_inputs([_make_vk_input(vk, False), _make_vk_input(vk, True)])
                else:
                    self.press_combo(token)
            else:
                # Unrecognized {TOKEN} is typed literally
                self._type_unicode(match.group(0))
            pos = match.end()

        if pos < len(text):
            self._type_unicode(text[pos:])
