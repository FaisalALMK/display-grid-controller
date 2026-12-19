# Display Grid & Input Controller

A lightweight Windows tool that detects connected displays, overlays a pixel-accurate coordinate grid, and lets you control your machine explicitly via:

1. **Desktop Grid Preview + CMD Console** (`py app.py` or `launch.bat`)
2. **Localhost Live MJPEG Web Feed with Direct Mouse & Keyboard Control** (`py app.py --web`)

Bound strictly to `127.0.0.1` with no background listeners — it acts only on explicit user input.

## Requirements

- Windows 10/11
- Python 3.10+ (`py` launcher recommended on multi-Python setups)
- Packages: `mss`, `Pillow` (`tkinter` included with Python)

## Quick Start

### Desktop Preview + CMD Console
```powershell
py app.py
# or double-click launch.bat
```
Flags: `--no-gui`, `--grid 100`, `--out path.png`, `--exec "<cmd>"`.

### Live Browser Feed (Direct Mouse & Keyboard)
```powershell
py app.py --web --port 8765 --grid 100
```
Open `http://127.0.0.1:8765` in your browser. When **Control: ON** is active, left/right/middle clicks, drags, scroll wheel, and real keystrokes on the feed are forwarded directly via Win32 `SendInput`. Toggle **Follow Hover** if you also want cursor movement on hover.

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
| `snap` | Recapture screenshot + grid and refresh preview |
| `grid 100` | Change grid spacing (25–1000px) and recapture |
| `displays` | Show connected displays and current cursor position |
| `help` / `exit` | Show help or quit |

## Project Structure

- `app.py` — Entry point (GUI preview, CMD console, `--exec`, `--web`)
- `input_controller.py` — Win32 display detection & `SendInput` mouse/keyboard layer
- `grid_capture.py` — Fast screenshot capture with cached coordinate grid overlay
- `command_parser.py` — Chained command tokenizer & executor
- `web_viewer.py` — Localhost MJPEG stream & direct `/input` forwarding server
- `launch.bat` — Windows double-click launcher
