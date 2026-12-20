"""Local GPU LLM manager (llama-server CUDA runner, GGUF scanner, nvidia-smi telemetry, and local agent loop)."""

from __future__ import annotations

import base64
from collections import deque
import ctypes
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from command_parser import execute_line
from input_controller import get_displays

DEFAULT_MODELS_DIR = Path(__file__).resolve().parent / "models"
DEFAULT_RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"
DEFAULT_LLM_PORT = 8766
VK_ESCAPE = 0x1B

_QUANT_RE = re.compile(r"\b(IQ[1-4]_[A-Z0-9_]+|Q[2-8]_[0-9A-Z_]+|BF16|F16|F32)\b", re.IGNORECASE)

_GPU_CACHE: dict[str, Any] | None = None
_GPU_CACHE_TS: float = 0.0
_GPU_CACHE_TTL: float = 1.5

_AGENT_SYSTEM_PROMPT = """You are a fast local Windows desktop agent controlling a display via explicit commands.
Reply with ONLY ONE command line to execute next (no markdown, no explanation), OR reply with DONE when the goal is complete.

Available commands:
- X:Y LC          (move to pixel X:Y and left click)
- X:Y RC          (right click at X:Y)
- X:Y LC2         (double left click at X:Y)
- k"text"         (type text into the focused app, supports {ENTER}, {TAB}, {CTRL+C})
- key ctrl+t      (press a key combo, e.g. key enter, key esc, key ctrl+a)
- scroll -3       (scroll wheel: + up, - down)
- drag X1:Y1 X2:Y2
- aim dx:dy       (relative FPS mouse look)
- hold w 400      (hold key for ms)
- wait 300        (wait ms)
- DONE            (goal achieved)

Keep responses minimal and exact — one single line only."""


def _esc_pressed() -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
    except Exception:
        return False


def get_gpu_info(force: bool = False) -> dict[str, Any]:
    """Query NVIDIA GPU telemetry via nvidia-smi (cached 1.5s)."""
    global _GPU_CACHE, _GPU_CACHE_TS
    now = time.monotonic()
    if not force and _GPU_CACHE is not None and (now - _GPU_CACHE_TS) < _GPU_CACHE_TTL:
        return _GPU_CACHE

    smi = shutil.which("nvidia-smi")
    if smi is None:
        info: dict[str, Any] = {"available": False, "error": "nvidia-smi not found"}
        _GPU_CACHE = info
        _GPU_CACHE_TS = now
        return info

    try:
        creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        out = subprocess.check_output(
            [
                smi,
                "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            text=True,
            creationflags=creationflags,
        ).strip()
        first_line = out.splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        total_mb = int(float(parts[1]))
        used_mb = int(float(parts[2]))
        free_mb = int(float(parts[3]))
        util_pct = int(float(parts[4])) if parts[4].replace(".", "", 1).isdigit() else 0
        temp_c = int(float(parts[5])) if parts[5].replace(".", "", 1).isdigit() else 0
        info = {
            "available": True,
            "name": parts[0],
            "total_mb": total_mb,
            "used_mb": used_mb,
            "free_mb": free_mb,
            "util_pct": util_pct,
            "temp_c": temp_c,
        }
    except Exception as exc:
        info = {"available": False, "error": str(exc)}

    _GPU_CACHE = info
    _GPU_CACHE_TS = now
    return info


def find_llama_server(runtime_dir: Path = DEFAULT_RUNTIME_DIR) -> str | None:
    """Locate llama-server executable in runtime/, PATH, or winget packages."""
    candidates = [
        runtime_dir / "llama-server.exe",
        runtime_dir / "llama-server",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)

    in_path = shutil.which("llama-server")
    if in_path:
        return in_path

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        pattern = os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "ggml.llamacpp*", "**", "llama-server.exe")
        matches = glob.glob(pattern, recursive=True)
        if matches:
            return matches[0]

    return None


def _extract_quant(filename: str) -> str:
    m = _QUANT_RE.search(filename)
    return m.group(1).upper() if m else "UNKNOWN"


def _stem_prefix(filename: str) -> str:
    stem = Path(filename).stem.lower()
    for sep in ("-q", "_q", "-iq", "_iq", "-f16", "_f16", "-bf16", "_bf16", "-mmproj", "_mmproj"):
        idx = stem.find(sep)
        if idx > 0:
            return stem[:idx]
    return stem


def scan_models(
    models_dir: Path = DEFAULT_MODELS_DIR,
    free_vram_mb: int | None = None,
) -> list[dict[str, Any]]:
    """Recursively scan models_dir for .gguf LLMs and auto-pair mmproj vision projectors."""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    gguf_files = sorted(models_dir.rglob("*.gguf"))
    projectors: list[Path] = []
    mains: list[Path] = []

    for f in gguf_files:
        if not f.is_file():
            continue
        if "mmproj" in f.name.lower():
            projectors.append(f)
        else:
            mains.append(f)

    # Group projectors by parent folder for fast pairing
    proj_by_dir: dict[Path, list[Path]] = {}
    for p in projectors:
        proj_by_dir.setdefault(p.parent, []).append(p)

    results: list[dict[str, Any]] = []
    for m in mains:
        stat = m.stat()
        size_mb = round(stat.st_size / (1024 * 1024), 1)
        size_gb = round(stat.st_size / (1024 * 1024 * 1024), 2)
        rel_path = m.relative_to(models_dir).as_posix()

        # Auto-pair vision mmproj: prefer exact prefix match in same dir, then sole mmproj in same dir
        paired_mmproj: Path | None = None
        same_dir_projs = proj_by_dir.get(m.parent, [])
        if same_dir_projs:
            m_pref = _stem_prefix(m.name)
            for p in same_dir_projs:
                if _stem_prefix(p.name) == m_pref or m_pref in p.stem.lower():
                    paired_mmproj = p
                    break
            if paired_mmproj is None and len(same_dir_projs) == 1:
                paired_mmproj = same_dir_projs[0]

        mmproj_mb = round(paired_mmproj.stat().st_size / (1024 * 1024), 1) if paired_mmproj else 0.0
        mmproj_rel = paired_mmproj.relative_to(models_dir).as_posix() if paired_mmproj else None

        # Conservative VRAM estimate: weights * 1.15 + KV/compute overhead (~450 MiB) + mmproj
        est_vram_mb = int(round(size_mb * 1.15 + 450 + mmproj_mb))
        fits_vram = (est_vram_mb <= free_vram_mb) if free_vram_mb is not None else None

        results.append(
            {
                "name": m.stem,
                "filename": m.name,
                "rel_path": rel_path,
                "size_mb": size_mb,
                "size_gb": size_gb,
                "quant": _extract_quant(m.name),
                "has_vision": paired_mmproj is not None,
                "mmproj_rel_path": mmproj_rel,
                "mmproj_mb": mmproj_mb,
                "est_vram_mb": est_vram_mb,
                "fits_vram": fits_vram,
            }
        )

    return results


def _resolve_model_path(models_dir: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside models_dir (blocks path traversal)."""
    base = models_dir.resolve()
    target = (base / rel_path).resolve()
    if target == base or base not in target.parents:
        raise ValueError("Invalid model path: must stay inside models/ folder")
    if not target.is_file() or target.suffix.lower() != ".gguf":
        raise FileNotFoundError(f"Model file not found: {rel_path}")
    return target


class LocalLLMManager:
    """Manages loading/unloading a single local GGUF model on GPU via llama-server."""

    def __init__(
        self,
        models_dir: Path = DEFAULT_MODELS_DIR,
        runtime_dir: Path = DEFAULT_RUNTIME_DIR,
        llm_port: int = DEFAULT_LLM_PORT,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.runtime_dir = Path(runtime_dir)
        self.llm_port = int(llm_port)
        self.models_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=25)
        self._state: str = "idle"  # idle | loading | ready | error
        self._loaded_model: dict[str, Any] | None = None
        self._gpu_layers: int = 99
        self._ctx_size: int = 4096
        self._last_error: str | None = None
        self._last_latency_ms: float | None = None
        self._last_tps: float | None = None

        self._agent_stop = threading.Event()
        self._agent_running = False
        self._agent_goal = ""
        self._agent_logs: deque[dict[str, Any]] = deque(maxlen=40)

    def _base_url(self) -> str:
        return f"http://127.0.0.1:{self.llm_port}"

    def _read_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        if proc.stderr is None:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr_tail.append(line)
        except Exception:
            pass

    def _wait_health(self, proc: subprocess.Popen[bytes], timeout_s: float = 90.0) -> None:
        deadline = time.monotonic() + timeout_s
        health_url = f"{self._base_url()}/health"
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                with self._lock:
                    if self._proc is proc:
                        self._state = "error"
                        tail = " | ".join(list(self._stderr_tail)[-4:])
                        self._last_error = f"llama-server exited ({proc.returncode}): {tail}"
                return
            try:
                with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                    if resp.status == 200:
                        with self._lock:
                            if self._proc is proc:
                                self._state = "ready"
                                self._last_error = None
                        return
            except Exception:
                pass
            time.sleep(0.35)

        with self._lock:
            if self._proc is proc and self._state == "loading":
                self._state = "error"
                self._last_error = "Timed out waiting for llama-server /health"

    def load_model(self, rel_path: str, gpu_layers: int = 99, ctx_size: int = 4096) -> dict[str, Any]:
        """Validate model path, stop any active model, and launch llama-server on GPU."""
        model_path = _resolve_model_path(self.models_dir, rel_path)
        runtime_bin = find_llama_server(self.runtime_dir)
        if runtime_bin is None:
            raise RuntimeError(
                "llama-server not found. Install with: winget install ggml.llamacpp "
                "or drop llama-server.exe into runtime/"
            )

        gpu = get_gpu_info(force=True)
        models = scan_models(self.models_dir, free_vram_mb=gpu.get("free_mb"))
        meta = next((m for m in models if m["rel_path"] == model_path.relative_to(self.models_dir).as_posix()), None)

        mmproj_path: Path | None = None
        if meta and meta.get("mmproj_rel_path"):
            mmproj_path = _resolve_model_path(self.models_dir, meta["mmproj_rel_path"])

        self.unload_model()

        gpu_layers = max(0, min(999, int(gpu_layers)))
        ctx_size = max(512, min(32768, int(ctx_size)))

        cmd = [
            runtime_bin,
            "-m", str(model_path),
            "-ngl", str(gpu_layers),
            "-c", str(ctx_size),
            "--host", "127.0.0.1",
            "--port", str(self.llm_port),
        ]
        if mmproj_path is not None:
            cmd.extend(["--mmproj", str(mmproj_path)])

        creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        self._stderr_tail.clear()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )

        with self._lock:
            self._proc = proc
            self._state = "loading"
            self._loaded_model = meta or {"rel_path": rel_path, "name": model_path.stem, "has_vision": False}
            self._gpu_layers = gpu_layers
            self._ctx_size = ctx_size
            self._last_error = None

        threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()
        threading.Thread(target=self._wait_health, args=(proc,), daemon=True).start()
        return self.status()

    def unload_model(self) -> dict[str, Any]:
        """Stop any running agent loop and terminate llama-server to release GPU VRAM."""
        self.stop_agent_loop()
        with self._lock:
            proc = self._proc
            self._proc = None
            self._state = "idle"
            self._loaded_model = None
            self._last_error = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        get_gpu_info(force=True)
        return self.status()

    def status(self, force_gpu: bool = False) -> dict[str, Any]:
        gpu = get_gpu_info(force=force_gpu)
        free_mb = gpu.get("free_mb") if gpu.get("available") else None
        models = scan_models(self.models_dir, free_vram_mb=free_mb)
        runtime_bin = find_llama_server(self.runtime_dir)

        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is not None and self._state in ("loading", "ready"):
                self._state = "error"
                tail = " | ".join(list(self._stderr_tail)[-4:])
                self._last_error = f"llama-server exited ({proc.returncode}): {tail}"
            state = self._state
            loaded = self._loaded_model
            gpu_layers = self._gpu_layers
            ctx_size = self._ctx_size
            last_error = self._last_error
            last_latency = self._last_latency_ms
            last_tps = self._last_tps
            agent_running = self._agent_running
            agent_goal = self._agent_goal
            logs = list(self._agent_logs)

        return {
            "gpu": gpu,
            "models_dir": str(self.models_dir),
            "runtime_path": runtime_bin,
            "runtime_installed": runtime_bin is not None,
            "models": models,
            "state": state,
            "loaded_model": loaded,
            "gpu_layers": gpu_layers,
            "ctx_size": ctx_size,
            "llm_port": self.llm_port,
            "last_error": last_error,
            "last_latency_ms": last_latency,
            "last_tps": last_tps,
            "agent_running": agent_running,
            "agent_goal": agent_goal,
            "agent_logs": logs,
        }

    def chat(
        self,
        prompt: str,
        image_jpeg: bytes | None = None,
        system_prompt: str | None = None,
        max_tokens: int = 256,
        temperature: float = 0.2,
    ) -> dict[str, Any]:
        """Send a local chat/vision request to llama-server and measure exact latency."""
        with self._lock:
            if self._state != "ready":
                raise RuntimeError(f"Local model is not ready (state={self._state})")
            has_vision = bool(self._loaded_model and self._loaded_model.get("has_vision"))

        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        if image_jpeg is not None and has_vision:
            b64 = base64.b64encode(image_jpeg).decode("ascii")
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            )
        else:
            messages.append({"role": "user", "content": prompt})

        body = json.dumps(
            {
                "messages": messages,
                "max_tokens": max(16, min(2048, int(max_tokens))),
                "temperature": float(temperature),
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{self._base_url()}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latency_ms = (time.perf_counter() - t0) * 1000.0

        text = data["choices"][0]["message"]["content"].strip()
        timings = data.get("timings") or {}
        tps = timings.get("predicted_per_second")
        if tps is None:
            comp_tokens = (data.get("usage") or {}).get("completion_tokens", 0)
            tps = (comp_tokens / (latency_ms / 1000.0)) if (comp_tokens and latency_ms > 0) else None

        with self._lock:
            self._last_latency_ms = round(latency_ms, 1)
            self._last_tps = round(float(tps), 1) if tps is not None else None

        return {
            "reply": text,
            "latency_ms": round(latency_ms, 1),
            "tokens_per_sec": round(float(tps), 1) if tps is not None else None,
            "used_vision": bool(image_jpeg is not None and has_vision),
        }

    def run_agent_step(
        self,
        goal: str,
        display: str,
        capture_mgr: Any,
        controller: Any,
    ) -> dict[str, Any]:
        """Run one local LLM agent step: capture -> local inference -> execute command."""
        t0 = time.perf_counter()
        jpeg, cap_stats = capture_mgr.get_frame_once(display=display, qv=8)
        capture_ms = (time.perf_counter() - t0) * 1000.0

        info = get_displays()
        prompt = (
            f"Goal: {goal}\n"
            f"Active display: D{display} | Virtual desktop: {info['virtual']['width']}x{info['virtual']['height']}\n"
            "Return the single next command line, or DONE."
        )
        res = self.chat(
            prompt=prompt,
            image_jpeg=jpeg,
            system_prompt=_AGENT_SYSTEM_PROMPT,
            max_tokens=80,
            temperature=0.1,
        )
        cmd = res["reply"].splitlines()[0].strip().strip("`")
        done = cmd.upper() == "DONE"
        exec_logs: list[str] = []
        exec_ms = 0.0
        had_error = False

        if not done and cmd:
            t_ex = time.perf_counter()
            exec_res = execute_line(cmd, controller, info)
            exec_ms = (time.perf_counter() - t_ex) * 1000.0
            exec_logs = exec_res.logs
            had_error = exec_res.had_error

        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "cmd": cmd,
            "done": done,
            "capture_ms": round(capture_ms, 1),
            "backend": cap_stats.get("backend", "?"),
            "llm_ms": res["latency_ms"],
            "tps": res["tokens_per_sec"],
            "exec_ms": round(exec_ms, 1),
            "used_vision": res["used_vision"],
            "logs": exec_logs,
            "had_error": had_error,
        }
        with self._lock:
            self._agent_logs.append(entry)
        return entry

    def start_agent_loop(
        self,
        goal: str,
        display: str,
        capture_mgr: Any,
        controller: Any,
        max_steps: int = 30,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state != "ready":
                raise RuntimeError("Load a local model onto GPU before starting the agent loop")
            if self._agent_running:
                return self.status()
            self._agent_stop.clear()
            self._agent_running = True
            self._agent_goal = goal

        def _loop() -> None:
            try:
                for _ in range(max(1, int(max_steps))):
                    if self._agent_stop.is_set() or _esc_pressed():
                        break
                    try:
                        step = self.run_agent_step(goal, display, capture_mgr, controller)
                        if step.get("done"):
                            break
                    except Exception as exc:
                        with self._lock:
                            self._agent_logs.append(
                                {"ts": time.strftime("%H:%M:%S"), "cmd": "", "error": str(exc), "had_error": True}
                            )
                        break
                    time.sleep(0.05)
            finally:
                with self._lock:
                    self._agent_running = False

        threading.Thread(target=_loop, daemon=True).start()
        return self.status()

    def stop_agent_loop(self) -> dict[str, Any]:
        self._agent_stop.set()
        with self._lock:
            self._agent_running = False
        return self.status()

    def shutdown(self) -> None:
        self.unload_model()
