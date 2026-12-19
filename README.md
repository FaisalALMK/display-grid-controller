# Display Grid & Input Controller v2

A fast, lightweight Windows tool that detects connected displays, overlays a crisp pixel-accurate coordinate grid, and lets you control your machine explicitly in **under 30 ms local latency** via:

1. **Localhost 60 FPS DXGI Live Web Feed with WebSocket Direct Control** (`py app.py --web`)
2. **Desktop Grid Preview + CMD Console** (`py app.py` or `launch.bat`)
3. **Built-in Reactive Engine** (`reactive_engine.py` — `wait_pixel_color`, `watch_region_trigger`, `run_macro`)

Bound strictly to `127.0.0.1` with no background listeners — it acts only on explicit user input.

## v2 Performance Architecture

| Component | v1 (Before) | v2 (Now) |
|---|---|---|
| Screen capture (1080p) | `mss` GDI `~44 ms` | **DXGI `ddagrab` GPU `~17 ms` (58–60 FPS)** |
| Grid overlay | Server-side RGBA paste `+14 ms` | **Client-side HTML5 Canvas `0.0 ms`** |
| Browser input | HTTP `POST /input` `~5–15 ms` | **Persistent WebSocket `/ws` `< 2 ms` RTT** |
| Click/key hold defaults | `25 ms` hardcoded | **`4 ms` configurable** |
| CLI `--exec` | Cold Python process `~300 ms` | **Daemon fast-path `< 10 ms`** (when `--web` is running) |
| Reactive triggers | External script needed | **Built-in `reactive_engine.py` (`waitcolor`)** |

## Requirements

- Windows 10/11
- Python 3.10+ (`py` launcher recommended on multi-Python setups)
- Packages: `mss`, `Pillow`, `aiohttp` (`tkinter` included with Python)
- Optional (for 60 FPS GPU capture): `ffmpeg` on `PATH` (falls back smoothly to `mss` if missing)

## Quick Start

### Live Browser Feed (60 FPS DXGI + WebSocket)
```powershell
py app.py --web --port 8765 --display 1 --fps 60 --grid 100
```
Open `http://127.0.0.1:8765` in your browser. Choose **D1 / D2 / All**, **Grid (Off / 50 / 100 / 200)**, **FPS (30 / 60)**, and **Quality (Fast / Balanced / Sharp)**. When **Control: ON** is active, mouse clicks, drags, wheel scroll, and real keystrokes forward directly over WebSocket via Win32 `SendInput`. Live backend, FPS, and WebSocket RTT telemetry appear in the header.

### Desktop Preview + CMD Console
```powershell
py app.py
# or double-click launch.bat
```
Flags: `--no-gui`, `--grid 100`, `--out path.jpg` (fast JPEG) or `.png`, `--exec "<cmd>"`, `--standalone`.

## CMD Commands

Chain multiple commands on one line separated by spaces:

| Command | Action |
|---|---|
| `750:500` | Move mouse to virtual desktop coordinate `(750, 500)` |
| `D2:750:500` | Move mouse relative to Display 2's top-left corner |
| `LC` / `RC` / `MC` | Single Left / Right / Middle click |
| `LCL` / `RCL` / `MCL` | Long click (default `600ms`; optional `:ms`, e.g. `RCL:1000`) |
| `LC2` / `RC2` / `RC3` / `MC3` | Click `N` times |
| `k"Hello World!"` | Type text into the active app (supports `{ENTER}`, `{TAB}`, `{CTRL+C}`, etc.) |
| `key ctrl+shift+s` | Press a key combination |
| `scroll -3` | Scroll mouse wheel (`+` up, `-` down) |
| `drag 100:100 300:300` | Drag left mouse button between coordinates |
| `wait 300` | Wait `300ms` |
| `waitcolor 500:500 255,0,0 3000` | Wait up to `3000ms` for pixel RGB match (~200 Hz) |
| `snap` | Recapture screenshot + grid and refresh preview |
| `grid 100` | Change grid spacing (25–1000px) and recapture |
| `displays` | Show connected displays and current cursor position |
| `help` / `exit` | Show help or quit |

## Project Structure

- `app.py` — Entry point (fast daemon `--exec`, GUI preview, CMD console, `--web`)
- `fast_capture.py` — Shared DXGI (`ffmpeg ddagrab`) 60 FPS capture hub with `mss` fallback & idle auto-stop
- `web_viewer.py` — `aiohttp` localhost server with WebSocket `/ws` input, MJPEG stream, and client-side Canvas grid
- `input_controller.py` — DPI-aware Win32 display detection (TTL-cached) & sub-5ms `SendInput` layer
- `reactive_engine.py` — Built-in low-latency color triggers and timed macro runner
- `grid_capture.py` — Cached-overlay screenshot renderer (fast `.jpg` or lossless `.png`)
- `command_parser.py` — Chained command tokenizer & executor
- `launch.bat` — Windows double-click launcher
