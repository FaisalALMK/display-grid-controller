"""Command tokenizer and executor for Display Grid & Input Controller."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from typing import Any, Callable

from input_controller import format_displays_table

HELP_TEXT = """Commands (chain multiple on one line separated by spaces):
  X:Y               Move mouse to virtual coordinate (e.g. 750:500 or -500:300)
  D<n>:X:Y          Move mouse relative to display n (e.g. D2:750:500)
  LC | RC | MC      Single Left / Right / Middle click
  LCL | RCL | MCL   Long click (600ms default; or LCL:1000 for custom ms)
  LC<N> | RC<N> | MC<N>  Multi-click N times (e.g. RC2, RC3, LC2)
  k"text"           Type text in active app (supports {ENTER}, {TAB}, {CTRL+C}, etc.)
  key <combo>       Press key combination (e.g. key ctrl+shift+s, key alt+tab)
  scroll <n>        Scroll wheel (+ up, - down; e.g. scroll -3)
  drag <X1:Y1> <X2:Y2>  Drag left mouse button from X1:Y1 to X2:Y2
  aim <dx>:<dy>     Relative raw mouse look (for 3D FPS games, e.g. aim 180:0)
  hold <key> <ms>   Hold a key down for ms (e.g. hold s 500)
  wait <ms>         Pause for milliseconds (e.g. wait 300)
  waitcolor <X:Y> <R,G,B> [timeout_ms]  Wait until pixel matches RGB (~200 Hz)
  snap              Recapture desktop grid image and refresh preview
  grid <step>       Change grid spacing in pixels (25..1000) and recapture
  displays          Show connected displays layout and cursor position
  help              Show this help message
  exit | quit       Close the app

Example:
  750:500 LC2 k"Text_Hello_There!" {ENTER}
"""

_COORD_RE = re.compile(r"^(-?\d+):(-?\d+)$")
_DISPLAY_COORD_RE = re.compile(r"^[Dd](\d+):(-?\d+):(-?\d+)$")
_CLICK_RE = re.compile(r"^([LlRrMm][Cc])(?:([Ll])(?::(\d+))?|(\d+))?$")
_KEY_TEXT_RE = re.compile(r'^[Kk]"(.*)"$', re.DOTALL)

_BTN_NAMES = {"LC": "left", "RC": "right", "MC": "middle"}


@dataclass
class ExecutionResult:
    logs: list[str] = field(default_factory=list)
    should_exit: bool = False
    should_snap: bool = False
    new_grid_step: int | None = None
    had_error: bool = False


def tokenize(line: str) -> list[str]:
    """Split a command line into tokens while preserving k"..." payloads."""
    tokens: list[str] = []
    i = 0
    n = len(line)

    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break

        # Preserve k"..." or K"..." with escaped quotes/backslashes inside
        if line[i] in ("k", "K") and i + 1 < n and line[i + 1] == '"':
            prefix = line[i]
            i += 2
            buf: list[str] = []
            closed = False
            while i < n:
                ch = line[i]
                if ch == "\\" and i + 1 < n and line[i + 1] in ('"', "\\"):
                    buf.append(line[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    closed = True
                    i += 1
                    break
                buf.append(ch)
                i += 1
            if not closed:
                raise ValueError('Unclosed quote in k"..." command')
            tokens.append(f'{prefix}"{"".join(buf)}"')
            continue

        start = i
        while i < n and not line[i].isspace():
            i += 1
        tokens.append(line[start:i])

    return tokens


def _resolve_coord(token: str, displays_info: dict[str, Any]) -> tuple[int, int]:
    m_disp = _DISPLAY_COORD_RE.match(token)
    if m_disp:
        disp_idx = int(m_disp.group(1))
        rx = int(m_disp.group(2))
        ry = int(m_disp.group(3))
        for d in displays_info["displays"]:
            if d["index"] == disp_idx:
                return (d["left"] + rx, d["top"] + ry)
        raise ValueError(f"Display D{disp_idx} not found")

    m_coord = _COORD_RE.match(token)
    if m_coord:
        return (int(m_coord.group(1)), int(m_coord.group(2)))

    raise ValueError(f"Invalid coordinate: {token!r}")


def execute_line(
    line: str,
    controller: Any,
    displays_info: dict[str, Any],
    on_snap: Callable[[int | None], str | None] | None = None,
) -> ExecutionResult:
    """Parse and execute a command line against controller."""
    res = ExecutionResult()
    stripped = line.strip()
    if not stripped:
        return res

    try:
        tokens = tokenize(stripped)
    except ValueError as exc:
        res.logs.append(f"ERROR: {exc}")
        res.had_error = True
        return res

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        upper = tok.upper()

        try:
            if upper in ("EXIT", "QUIT"):
                res.logs.append("Exiting...")
                res.should_exit = True
                break

            if upper in ("HELP", "?"):
                res.logs.append(HELP_TEXT.rstrip())
                i += 1
                continue

            if upper in ("DISPLAYS", "INFO"):
                cursor = controller.get_cursor_pos()
                res.logs.append(format_displays_table(displays_info, cursor=cursor))
                i += 1
                continue

            if upper in ("SNAP", "VIEW", "REFRESH"):
                res.should_snap = True
                if on_snap is not None:
                    msg = on_snap(None)
                    if msg:
                        res.logs.append(msg)
                else:
                    res.logs.append("Snap requested")
                i += 1
                continue

            if upper == "GRID":
                if i + 1 >= len(tokens):
                    raise ValueError("grid requires a pixel step (e.g. grid 200)")
                step = max(25, min(1000, int(tokens[i + 1])))
                res.new_grid_step = step
                res.should_snap = True
                if on_snap is not None:
                    msg = on_snap(step)
                    if msg:
                        res.logs.append(msg)
                else:
                    res.logs.append(f"Grid step set to {step}px")
                i += 2
                continue

            if upper == "WAIT":
                if i + 1 >= len(tokens):
                    raise ValueError("wait requires milliseconds (e.g. wait 300)")
                ms = max(0, int(tokens[i + 1]))
                time.sleep(ms / 1000.0)
                res.logs.append(f"Waited {ms}ms")
                i += 2
                continue

            if upper == "WAITCOLOR":
                if i + 2 >= len(tokens):
                    raise ValueError("waitcolor requires X:Y and R,G,B (e.g. waitcolor 500:500 255,0,0 3000)")
                x, y = _resolve_coord(tokens[i + 1], displays_info)
                rgb_parts = [int(p.strip()) for p in tokens[i + 2].split(",")]
                if len(rgb_parts) != 3:
                    raise ValueError("RGB must be three comma-separated ints (e.g. 255,0,0)")
                timeout_ms = 5000
                step_inc = 3
                if i + 3 < len(tokens) and tokens[i + 3].isdigit():
                    timeout_ms = int(tokens[i + 3])
                    step_inc = 4
                from reactive_engine import wait_pixel_color

                matched = wait_pixel_color(
                    x, y, (rgb_parts[0], rgb_parts[1], rgb_parts[2]), timeout_s=timeout_ms / 1000.0
                )
                res.logs.append(
                    f"waitcolor {x}:{y} {rgb_parts[0]},{rgb_parts[1]},{rgb_parts[2]} -> {'MATCH' if matched else 'TIMEOUT'}"
                )
                i += step_inc
                continue

            if upper == "SCROLL":
                if i + 1 >= len(tokens):
                    raise ValueError("scroll requires an integer delta (e.g. scroll -3)")
                delta = int(tokens[i + 1])
                controller.scroll(delta)
                res.logs.append(f"Scrolled {delta}")
                i += 2
                continue

            if upper == "KEY":
                if i + 1 >= len(tokens):
                    raise ValueError("key requires a key combo (e.g. key ctrl+c)")
                combo = tokens[i + 1]
                controller.press_combo(combo)
                res.logs.append(f"Pressed key combo {combo}")
                i += 2
                continue

            if upper == "DRAG":
                if i + 2 >= len(tokens):
                    raise ValueError("drag requires two coordinates (e.g. drag 100:100 300:300)")
                x1, y1 = _resolve_coord(tokens[i + 1], displays_info)
                x2, y2 = _resolve_coord(tokens[i + 2], displays_info)
                controller.drag(x1, y1, x2, y2)
                res.logs.append(f"Dragged {x1}:{y1} -> {x2}:{y2}")
                i += 3
                continue

            if upper == "AIM":
                if i + 1 >= len(tokens):
                    raise ValueError("aim requires dx:dy (e.g. aim 180:0)")
                dx, dy = _resolve_coord(tokens[i + 1], displays_info)
                controller.move_rel(dx, dy, steps=6, step_ms=6)
                res.logs.append(f"Aimed relative {dx}:{dy}")
                i += 2
                continue

            if upper == "HOLD":
                if i + 2 >= len(tokens):
                    raise ValueError("hold requires key and ms (e.g. hold s 500)")
                key_name = tokens[i + 1]
                hold_ms = max(0, int(tokens[i + 2]))
                controller.hold_key(key_name, hold_ms=hold_ms)
                res.logs.append(f"Held {key_name} for {hold_ms}ms")
                i += 3
                continue

            # k"..." keyboard text payload
            m_text = _KEY_TEXT_RE.match(tok)
            if m_text:
                payload = m_text.group(1)
                controller.type_text(payload)
                res.logs.append(f'Typed "{payload}"')
                i += 1
                continue

            # Coordinates X:Y or D<n>:X:Y
            if _DISPLAY_COORD_RE.match(tok) or _COORD_RE.match(tok):
                x, y = _resolve_coord(tok, displays_info)
                controller.move(x, y)
                res.logs.append(f"Moved mouse to {x}:{y}")
                i += 1
                continue

            # Mouse click variants: LC, RC, MC, LCL, RCL, MCL, LCL:1000, RC2, RC3, etc.
            m_click = _CLICK_RE.match(tok)
            if m_click:
                btn_code = m_click.group(1).upper()
                btn = _BTN_NAMES[btn_code]
                is_long = m_click.group(2) is not None
                hold_ms = int(m_click.group(3)) if m_click.group(3) is not None else 600
                count = int(m_click.group(4)) if m_click.group(4) is not None else 1

                if is_long:
                    controller.click(btn, long_press=True, hold_ms=hold_ms)
                    res.logs.append(f"Long {btn} click ({hold_ms}ms)")
                else:
                    controller.click(btn, count=count)
                    label = "Single" if count == 1 else f"{count}x"
                    res.logs.append(f"{label} {btn} click")
                i += 1
                continue

            raise ValueError(f"Unknown command: {tok!r} (type 'help' for usage)")

        except Exception as exc:
            res.logs.append(f"ERROR at {tok!r}: {exc}")
            res.had_error = True
            break

    return res
