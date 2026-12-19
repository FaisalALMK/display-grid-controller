"""Display Grid & Input Controller application."""

from __future__ import annotations

import argparse
import ctypes
import json
from pathlib import Path
import queue
import sys
import threading
from typing import Any
import urllib.request


def _try_daemon_exec(cmd: str, port: int = 8765) -> int | None:
    """Fast-path: dispatch --exec to running local server before heavy imports (<10ms)."""
    url = f"http://127.0.0.1:{port}/exec"
    body = json.dumps({"cmd": cmd}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=0.5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                for msg in data.get("logs", []):
                    print(msg)
                return 1 if data.get("had_error") else 0
    except Exception:
        return None
    return None

WDA_EXCLUDEFROMCAPTURE = 0x00000011


def _exclude_window_from_capture(root: Any) -> bool:
    """Ask Windows to hide the preview window from screen captures (best effort)."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        res = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        return bool(res)
    except Exception:
        return False


class GridPreviewApp:
    """Tkinter preview window running on the main thread alongside the CMD loop."""

    def __init__(
        self,
        displays_info: dict[str, Any],
        initial_image: Any,
        save_path: Path,
        grid_step: int,
        controller: Any,
    ) -> None:
        import tkinter as tk
        from tkinter import ttk
        from PIL import Image, ImageTk
        from grid_capture import capture_grid_image
        from input_controller import get_displays

        self._tk = tk
        self._ttk = ttk
        self._Image = Image
        self._ImageTk = ImageTk
        self._capture_grid_image = capture_grid_image
        self._get_displays = get_displays

        self.displays_info = displays_info
        self.current_image = initial_image
        self.save_path = save_path
        self.grid_step = grid_step
        self.controller = controller
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.stop_event = threading.Event()

        # Mapping state for hover coordinate readout
        self._photo: Any | None = None
        self._disp_offset_x = 0
        self._disp_offset_y = 0
        self._disp_scale = 1.0

        self.root = tk.Tk()
        self.root.title("Display Grid Preview — Explicit Command Control Only")
        self.root.configure(bg="#0f141c")
        self.root.geometry("1120x680")
        self.root.minsize(640, 400)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        _exclude_window_from_capture(self.root)
        self._render_image()

    def _build_ui(self) -> None:
        tk = self._tk
        ttk = self._ttk
        toolbar = tk.Frame(self.root, bg="#161d29", padx=10, pady=6)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        refresh_btn = tk.Button(
            toolbar,
            text="Refresh (snap)",
            command=self.refresh_capture,
            bg="#00a6c7",
            fg="#ffffff",
            activebackground="#008aa6",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        refresh_btn.pack(side=tk.LEFT, padx=(0, 10))

        tk.Label(
            toolbar,
            text="Grid:",
            bg="#161d29",
            fg="#cbd5e1",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        self.grid_var = tk.StringVar(value=str(self.grid_step))
        grid_combo = ttk.Combobox(
            toolbar,
            textvariable=self.grid_var,
            values=("50", "100", "150", "200"),
            width=6,
            state="readonly",
        )
        grid_combo.pack(side=tk.LEFT, padx=(6, 14))
        grid_combo.bind("<<ComboboxSelected>>", self._on_grid_changed)

        self.coord_var = tk.StringVar(value="Hover preview for X:Y coordinate (click to print)")
        tk.Label(
            toolbar,
            textvariable=self.coord_var,
            bg="#161d29",
            fg="#38bdf8",
            font=("Consolas", 10, "bold"),
        ).pack(side=tk.LEFT, padx=(4, 0))

        virt = self.displays_info["virtual"]
        info_text = f"{len(self.displays_info['displays'])} display(s) | {virt['width']}x{virt['height']}"
        tk.Label(
            toolbar,
            text=info_text,
            bg="#161d29",
            fg="#94a3b8",
            font=("Segoe UI", 9),
        ).pack(side=tk.RIGHT)

        self.canvas = tk.Canvas(self.root, bg="#0b0f16", highlightthickness=0)
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._render_image())
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.canvas.bind("<Button-1>", self._on_canvas_click)

    def _on_grid_changed(self, _event: Any) -> None:
        try:
            self.grid_step = int(self.grid_var.get())
        except ValueError:
            return
        self.refresh_capture()

    def _canvas_to_virtual(self, cx: int, cy: int) -> tuple[int, int] | None:
        img_w, img_h = self.current_image.size
        if img_w <= 0 or img_h <= 0 or self._disp_scale <= 0:
            return None
        ix = (cx - self._disp_offset_x) / self._disp_scale
        iy = (cy - self._disp_offset_y) / self._disp_scale
        if ix < 0 or iy < 0 or ix >= img_w or iy >= img_h:
            return None
        virt = self.displays_info["virtual"]
        vx = int(round(virt["left"] + ix))
        vy = int(round(virt["top"] + iy))
        return (vx, vy)

    def _on_mouse_move(self, event: Any) -> None:
        coord = self._canvas_to_virtual(event.x, event.y)
        if coord is None:
            self.coord_var.set("Outside display area")
        else:
            self.coord_var.set(f"Hover: {coord[0]}:{coord[1]}")

    def _on_canvas_click(self, event: Any) -> None:
        coord = self._canvas_to_virtual(event.x, event.y)
        if coord is not None:
            coord_str = f"{coord[0]}:{coord[1]}"
            self.coord_var.set(f"Copied: {coord_str}")
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(coord_str)
            except Exception:
                pass
            print(f"\n[Preview clicked] {coord_str} (copied to clipboard)\ngrid> ", end="", flush=True)

    def _render_image(self) -> None:
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return

        img_w, img_h = self.current_image.size
        scale = min(cw / img_w, ch / img_h)
        new_w = max(1, int(round(img_w * scale)))
        new_h = max(1, int(round(img_h * scale)))

        resized = self.current_image.resize((new_w, new_h), self._Image.Resampling.LANCZOS)
        self._photo = self._ImageTk.PhotoImage(resized)
        self._disp_scale = scale
        self._disp_offset_x = (cw - new_w) // 2
        self._disp_offset_y = (ch - new_h) // 2

        self.canvas.delete("all")
        self.canvas.create_image(
            self._disp_offset_x,
            self._disp_offset_y,
            anchor=self._tk.NW,
            image=self._photo,
        )

    def refresh_capture(self, new_grid_step: int | None = None) -> str:
        if new_grid_step is not None:
            self.grid_step = max(25, min(1000, int(new_grid_step)))
            self.grid_var.set(str(self.grid_step))
        self.displays_info = self._get_displays(force_refresh=True)
        img, out = self._capture_grid_image(
            self.displays_info,
            grid_step=self.grid_step,
            save_path=self.save_path,
            cursor_pos=self.controller.get_cursor_pos(),
        )
        self.current_image = img
        self._render_image()
        return f"Saved grid image -> {out} (grid={self.grid_step}px)"

    def request_snap(self, new_grid_step: int | None = None) -> str:
        """Thread-safe snap request invoked from the CMD worker thread."""
        done = threading.Event()
        holder: list[str] = []
        self.ui_queue.put(("snap", (new_grid_step, done, holder)))
        done.wait(timeout=10.0)
        return holder[0] if holder else "Grid refresh queued"

    def request_exit(self) -> None:
        self.stop_event.set()
        self.ui_queue.put(("exit", None))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "exit":
                    self._on_close()
                    return
                if kind == "snap":
                    new_step, done, holder = payload
                    try:
                        holder.append(self.refresh_capture(new_step))
                    except Exception as exc:
                        holder.append(f"ERROR refreshing capture: {exc}")
                    finally:
                        done.set()
        except queue.Empty:
            pass
        if not self.stop_event.is_set():
            self.root.after(100, self._poll_queue)

    def _on_close(self) -> None:
        self.stop_event.set()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.after(100, self._poll_queue)
        self.root.mainloop()


def _print_banner(displays_info: dict[str, Any], saved_path: Path | None, cursor: tuple[int, int]) -> None:
    from input_controller import format_displays_table

    print("=" * 68)
    print("Display Grid & Input Controller v2")
    print("Safety: Executes ONLY explicit commands entered here or via --exec.")
    print("No background listeners or autonomous actions. Type 'exit' or Ctrl+C.")
    print("=" * 68)
    print(format_displays_table(displays_info, cursor=cursor))
    if saved_path is not None:
        print(f"Grid Snapshot: {saved_path}")
    print("-" * 68)
    print("Type 'help' for commands (e.g. 750:500 LC | RC2 | RCL | k\"Hello!\").")


def _run_repl(
    controller: Any,
    state: dict[str, Any],
    on_snap: Any,
    stop_event: threading.Event,
    on_exit: Any | None = None,
) -> None:
    from command_parser import execute_line
    while not stop_event.is_set():
        try:
            line = input("grid> ")
        except EOFError:
            break
        except KeyboardInterrupt:
            print("\nExiting...")
            break

        result = execute_line(line, controller, state["displays_info"], on_snap=on_snap)
        for msg in result.logs:
            print(msg)
        if result.new_grid_step is not None:
            state["grid_step"] = result.new_grid_step
        if result.should_exit:
            break

    if on_exit is not None:
        on_exit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Display Grid & Input Controller v2")
    parser.add_argument("--no-gui", action="store_true", help="Run CMD console without tkinter preview window")
    parser.add_argument("--web", action="store_true", help="Start localhost DXGI 60 FPS live web viewer")
    parser.add_argument("--port", type=int, default=8765, help="Port for --web / daemon mode (default: 8765)")
    parser.add_argument("--display", default="1", help="Default display for --web: 1, 2, or all (default: 1)")
    parser.add_argument("--fps", type=int, default=60, help="Default FPS for --web (default: 60)")
    parser.add_argument("--exec", dest="exec_cmd", default=None, help="Execute command(s) once and exit")
    parser.add_argument("--standalone", action="store_true", help="Skip daemon fast-path for --exec")
    parser.add_argument("--grid", type=int, default=100, help="Major grid spacing in pixels (default: 100)")
    parser.add_argument(
        "--out",
        default=None,
        help="Output path for captured grid image (default: captures/grid_view.png)",
    )
    args = parser.parse_args(argv)

    # Fast-path: send --exec to already-running local server before importing PIL/tkinter/mss
    if args.exec_cmd is not None and not args.standalone:
        lower_cmd = args.exec_cmd.strip().lower()
        if "snap" not in lower_cmd and "grid" not in lower_cmd:
            rc = _try_daemon_exec(args.exec_cmd, port=args.port)
            if rc is not None:
                return rc

    if args.web:
        from web_viewer import serve

        serve(
            host="127.0.0.1",
            port=args.port,
            default_grid=max(0, min(1000, int(args.grid))),
            default_display=args.display,
            default_fps=args.fps,
        )
        return 0

    import tkinter as tk
    from tkinter import ttk
    from PIL import Image, ImageTk
    from command_parser import execute_line
    from grid_capture import DEFAULT_CAPTURE_PATH, capture_grid_image
    from input_controller import InputController, get_displays

    grid_step = max(25, min(1000, int(args.grid)))
    save_path = Path(args.out) if args.out else DEFAULT_CAPTURE_PATH

    controller = InputController()
    displays_info = get_displays()
    state: dict[str, Any] = {"displays_info": displays_info, "grid_step": grid_step}

    def cli_snap(new_step: int | None = None) -> str:
        if new_step is not None:
            state["grid_step"] = max(25, min(1000, int(new_step)))
        state["displays_info"] = get_displays(force_refresh=True)
        _img, out = capture_grid_image(
            state["displays_info"],
            grid_step=state["grid_step"],
            save_path=save_path,
            cursor_pos=controller.get_cursor_pos(),
        )
        return f"Saved grid image -> {out} (grid={state['grid_step']}px)"

    # One-shot --exec mode
    if args.exec_cmd is not None:
        result = execute_line(args.exec_cmd, controller, state["displays_info"], on_snap=cli_snap)
        for msg in result.logs:
            print(msg)
        return 1 if result.had_error else 0

    # Initial capture on launch
    initial_img, saved_path = capture_grid_image(
        displays_info,
        grid_step=grid_step,
        save_path=save_path,
        cursor_pos=controller.get_cursor_pos(),
    )
    _print_banner(displays_info, saved_path, controller.get_cursor_pos())

    # Headless CMD mode
    if args.no_gui:
        stop_event = threading.Event()
        _run_repl(controller, state, on_snap=cli_snap, stop_event=stop_event)
        return 0

    # GUI Preview (main thread) + Interactive CMD console (daemon thread)
    app = GridPreviewApp(displays_info, initial_img, save_path, grid_step, controller)
    repl_thread = threading.Thread(
        target=_run_repl,
        args=(controller, state, app.request_snap, app.stop_event, app.request_exit),
        daemon=True,
    )
    repl_thread.start()
    try:
        app.run()
    except KeyboardInterrupt:
        app.stop_event.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
