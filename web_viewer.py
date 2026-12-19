"""Localhost-only live MJPEG screen stream with direct real mouse & keyboard control."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import mss

from command_parser import execute_line
from grid_capture import render_frame
from input_controller import InputController, get_displays

_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Display Grid Live Feed</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: #0b0f16;
    color: #e2e8f0;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex;
    flex-direction: column;
    height: 100vh;
    overflow: hidden;
    user-select: none;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px;
    padding: 8px 14px;
    background: #141c28;
    border-bottom: 1px solid #1f2a3c;
  }
  header h1 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    color: #38bdf8;
    letter-spacing: 0.2px;
  }
  label {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    color: #94a3b8;
    cursor: pointer;
  }
  select, button {
    background: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 4px 8px;
    font-size: 12px;
  }
  button {
    font-weight: 600;
    cursor: pointer;
    padding: 5px 12px;
  }
  #ctrlBtn.on {
    background: #16a34a;
    border-color: #16a34a;
    color: #ffffff;
  }
  #ctrlBtn.off {
    background: #475569;
    border-color: #475569;
    color: #e2e8f0;
  }
  #coordReadout {
    font-family: Consolas, monospace;
    font-size: 12px;
    font-weight: 700;
    color: #38bdf8;
    margin-left: auto;
  }
  main {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    padding: 6px;
    background: #070a10;
  }
  #feed {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
    cursor: crosshair;
    border: 1px solid #1e293b;
    outline: none;
  }
  #feed:focus {
    border-color: #16a34a;
  }
  footer {
    background: #141c28;
    border-top: 1px solid #1f2a3c;
    padding: 6px 14px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-family: Consolas, monospace;
    font-size: 12px;
    color: #cbd5e1;
  }
  .hint { color: #64748b; }
  .err { color: #f87171; }
</style>
</head>
<body>
<header>
  <h1>Display Grid Live Feed (127.0.0.1)</h1>
  <button id="ctrlBtn" class="on" type="button">Control: ON</button>
  <label><input id="hoverChk" type="checkbox"> Follow Hover</label>
  <label>Grid
    <select id="gridSel">
      <option value="0">Off</option>
      <option value="50">50px</option>
      <option value="100" selected>100px</option>
      <option value="200">200px</option>
    </select>
  </label>
  <label>FPS
    <select id="fpsSel">
      <option value="5">5</option>
      <option value="15" selected>15</option>
      <option value="30">30</option>
    </select>
  </label>
  <label>Quality
    <select id="qualSel">
      <option value="60">60</option>
      <option value="75" selected>75</option>
      <option value="90">90</option>
    </select>
  </label>
  <span id="coordReadout">Hover for X:Y</span>
</header>
<main>
  <img id="feed" tabindex="0" draggable="false" alt="Live desktop feed">
</main>
<footer>
  <span id="statusText">Direct input ready. Click or press keys on the live feed.</span>
  <span class="hint">Left/Right/Middle click · Drag · Scroll · Real keyboard</span>
</footer>
<script>
  const feed = document.getElementById("feed");
  const ctrlBtn = document.getElementById("ctrlBtn");
  const hoverChk = document.getElementById("hoverChk");
  const gridSel = document.getElementById("gridSel");
  const fpsSel = document.getElementById("fpsSel");
  const qualSel = document.getElementById("qualSel");
  const coordReadout = document.getElementById("coordReadout");
  const statusText = document.getElementById("statusText");

  let controlOn = true;
  let virt = { left: 0, top: 0, width: 1, height: 1 };
  let isDragging = false;
  let lastMoveSent = 0;

  const BUTTON_NAMES = ["left", "middle", "right"];

  function setStatus(msg, isErr = false) {
    statusText.className = isErr ? "err" : "";
    statusText.textContent = msg;
  }

  function updateStream() {
    const g = gridSel.value;
    const f = fpsSel.value;
    const q = qualSel.value;
    feed.src = `/stream.mjpg?grid=${g}&fps=${f}&quality=${q}&t=${Date.now()}`;
  }

  async function refreshInfo() {
    try {
      const res = await fetch("/info");
      const data = await res.json();
      virt = data.displays_info.virtual;
    } catch (_) {}
  }

  function eventToVirtual(e) {
    const rect = feed.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    if (rx < 0 || ry < 0 || rx > 1 || ry > 1) return null;
    return {
      x: Math.round(virt.left + rx * virt.width),
      y: Math.round(virt.top + ry * virt.height),
    };
  }

  function sendInput(payload) {
    fetch("/input", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch((err) => setStatus(`Input error: ${err}`, true));
  }

  ctrlBtn.addEventListener("click", () => {
    controlOn = !controlOn;
    ctrlBtn.className = controlOn ? "on" : "off";
    ctrlBtn.textContent = controlOn ? "Control: ON" : "Control: OFF";
    setStatus(controlOn ? "Direct control ON." : "Direct control paused.");
    if (controlOn) feed.focus();
  });

  feed.addEventListener("contextmenu", (e) => {
    if (controlOn) e.preventDefault();
  });

  feed.addEventListener("mousedown", (e) => {
    if (!controlOn) return;
    e.preventDefault();
    feed.focus();
    const c = eventToVirtual(e);
    if (!c) return;
    isDragging = true;
    const btn = BUTTON_NAMES[e.button] || "left";
    sendInput({ type: "mousedown", button: btn, x: c.x, y: c.y });
    setStatus(`Mouse: ${btn} down @ ${c.x}:${c.y}`);
  });

  window.addEventListener("mouseup", (e) => {
    if (!controlOn || !isDragging) return;
    isDragging = false;
    const c = eventToVirtual(e);
    const btn = BUTTON_NAMES[e.button] || "left";
    if (c) {
      sendInput({ type: "mouseup", button: btn, x: c.x, y: c.y });
      setStatus(`Mouse: ${btn} up @ ${c.x}:${c.y}`);
    } else {
      sendInput({ type: "mouseup", button: btn });
      setStatus(`Mouse: ${btn} up`);
    }
  });

  feed.addEventListener("mousemove", (e) => {
    const c = eventToVirtual(e);
    if (!c) return;
    coordReadout.textContent = `Hover: ${c.x}:${c.y}`;
    if (!controlOn || (!isDragging && !hoverChk.checked)) return;
    const now = performance.now();
    if (now - lastMoveSent < 30) return;
    lastMoveSent = now;
    sendInput({ type: "move", x: c.x, y: c.y });
  });

  feed.addEventListener("wheel", (e) => {
    if (!controlOn) return;
    e.preventDefault();
    const c = eventToVirtual(e);
    if (!c) return;
    const delta = e.deltaY < 0 ? 3 : -3;
    sendInput({ type: "wheel", delta, x: c.x, y: c.y });
    setStatus(`Wheel: ${delta > 0 ? "up" : "down"} @ ${c.x}:${c.y}`);
  }, { passive: false });

  window.addEventListener("keydown", (e) => {
    if (!controlOn) return;
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : "";
    if (tag === "SELECT" || tag === "INPUT" || tag === "BUTTON") return;
    e.preventDefault();
    if (e.repeat) return;
    sendInput({
      type: "keydown",
      key: e.key,
      ctrl: e.ctrlKey,
      alt: e.altKey,
      shift: e.shiftKey,
    });
    setStatus(`Key: ${e.key} (down)`);
  });

  window.addEventListener("keyup", (e) => {
    if (!controlOn) return;
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : "";
    if (tag === "SELECT" || tag === "INPUT" || tag === "BUTTON") return;
    e.preventDefault();
    sendInput({
      type: "keyup",
      key: e.key,
      ctrl: e.ctrlKey,
      alt: e.altKey,
      shift: e.shiftKey,
    });
    setStatus(`Key: ${e.key} (up)`);
  });

  gridSel.addEventListener("change", updateStream);
  fpsSel.addEventListener("change", updateStream);
  qualSel.addEventListener("change", updateStream);

  gridSel.value = "__DEFAULT_GRID__";
  refreshInfo().then(() => {
    updateStream();
    feed.focus();
  });
</script>
</body>
</html>
"""


def _encode_jpeg(img, quality: int = 75) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(20, min(95, int(quality))))
    return buf.getvalue()


def _parse_int(params: dict[str, list[str]], key: str, default: int, lo: int, hi: int) -> int:
    try:
        val = int(params.get(key, [str(default)])[0])
    except ValueError:
        val = default
    return max(lo, min(hi, val))


def make_handler(default_grid: int = 100):
    controller = InputController()
    index_bytes = _INDEX_HTML.replace("__DEFAULT_GRID__", str(default_grid)).encode("utf-8")

    class ViewerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)

            if parsed.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(index_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(index_bytes)
                return

            if parsed.path == "/info":
                displays_info = get_displays()
                cursor = controller.get_cursor_pos()
                self._send_json(200, {"displays_info": displays_info, "cursor": list(cursor)})
                return

            if parsed.path == "/frame.jpg":
                grid = _parse_int(params, "grid", default_grid, 0, 1000)
                quality = _parse_int(params, "quality", 80, 20, 95)
                displays_info = get_displays()
                with mss.MSS() as sct:
                    img = render_frame(
                        displays_info,
                        grid_step=grid,
                        cursor_pos=controller.get_cursor_pos(),
                        sct=sct,
                    )
                jpeg = _encode_jpeg(img, quality=quality)
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpeg)
                return

            if parsed.path == "/stream.mjpg":
                grid = _parse_int(params, "grid", default_grid, 0, 1000)
                fps = _parse_int(params, "fps", 15, 1, 30)
                quality = _parse_int(params, "quality", 75, 20, 95)
                frame_interval = 1.0 / fps

                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.end_headers()

                displays_info = get_displays()
                last_info_refresh = time.monotonic()

                try:
                    with mss.MSS() as sct:
                        while True:
                            t0 = time.monotonic()
                            if t0 - last_info_refresh > 5.0:
                                displays_info = get_displays()
                                last_info_refresh = t0
                            img = render_frame(
                                displays_info,
                                grid_step=grid,
                                cursor_pos=controller.get_cursor_pos(),
                                sct=sct,
                            )
                            jpeg = _encode_jpeg(img, quality=quality)
                            part = (
                                b"--frame\r\n"
                                b"Content-Type: image/jpeg\r\n"
                                + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                                + jpeg
                                + b"\r\n"
                            )
                            self.wfile.write(part)
                            self.wfile.flush()
                            elapsed = time.monotonic() - t0
                            sleep_for = frame_interval - elapsed
                            if sleep_for > 0:
                                time.sleep(sleep_for)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            parsed = urlparse(self.path)

            if parsed.path == "/input":
                try:
                    payload = self._read_json()
                    ev_type = str(payload.get("type", "")).lower()

                    if ev_type == "move":
                        controller.move(int(payload["x"]), int(payload["y"]))
                    elif ev_type == "mousedown":
                        btn = str(payload.get("button", "left"))
                        x = int(payload["x"]) if "x" in payload and payload["x"] is not None else None
                        y = int(payload["y"]) if "y" in payload and payload["y"] is not None else None
                        controller.mouse_down(btn, x, y)
                    elif ev_type == "mouseup":
                        btn = str(payload.get("button", "left"))
                        x = int(payload["x"]) if "x" in payload and payload["x"] is not None else None
                        y = int(payload["y"]) if "y" in payload and payload["y"] is not None else None
                        controller.mouse_up(btn, x, y)
                    elif ev_type == "wheel":
                        if "x" in payload and "y" in payload:
                            controller.move(int(payload["x"]), int(payload["y"]))
                        controller.scroll(int(payload.get("delta", 0)))
                    elif ev_type in ("keydown", "keyup", "keytap"):
                        action = "tap" if ev_type == "keytap" else ev_type[3:]
                        controller.send_web_key(
                            str(payload.get("key", "")),
                            action=action,
                            ctrl=bool(payload.get("ctrl", False)),
                            alt=bool(payload.get("alt", False)),
                            shift=bool(payload.get("shift", False)),
                        )
                    else:
                        self._send_json(400, {"ok": False, "error": f"Unknown input type: {ev_type!r}"})
                        return

                    self._send_json(200, {"ok": True})
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if parsed.path == "/exec":
                try:
                    payload = self._read_json()
                    cmd = str(payload.get("cmd", "")).strip()
                except Exception as exc:
                    self._send_json(400, {"logs": [f"ERROR parsing request: {exc}"], "had_error": True})
                    return

                displays_info = get_displays()
                result = execute_line(cmd, controller, displays_info)
                self._send_json(200, {"logs": result.logs, "had_error": result.had_error})
                return

            self._send_json(404, {"ok": False, "error": "Not found"})

    return ViewerHandler


def serve(host: str = "127.0.0.1", port: int = 8765, default_grid: int = 100) -> None:
    handler = make_handler(default_grid=default_grid)
    server = ThreadingHTTPServer((host, int(port)), handler)
    actual_port = server.server_address[1]
    print(f"Display Grid Live Feed running at http://{host}:{actual_port}")
    print("Safety: Bound to localhost only. Direct mouse/key control active when Control is ON. Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping web viewer...")
    finally:
        server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Localhost live MJPEG web viewer for Display Grid")
    parser.add_argument("--port", type=int, default=8765, help="Local port (default: 8765)")
    parser.add_argument("--grid", type=int, default=100, help="Default grid spacing in pixels (0=Off)")
    args = parser.parse_args()
    serve(host="127.0.0.1", port=args.port, default_grid=args.grid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
