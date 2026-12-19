"""Hardware-accelerated DXGI Desktop Duplication capture (ffmpeg ddagrab) with MSS fallback."""

from __future__ import annotations

from collections import deque
import io
import shutil
import subprocess
import threading
import time
from typing import Any

import mss
from PIL import Image

from input_controller import get_displays


def _ffmpeg_available() -> str | None:
    return shutil.which("ffmpeg")


class FrameHub:
    """Thread-safe shared latest JPEG frame store with rolling latency telemetry."""

    def __init__(self, backend: str) -> None:
        self.backend = backend
        self._cond = threading.Condition()
        self._frame: bytes | None = None
        self._seq: int = 0
        self._last_ts: float = 0.0
        self._intervals_ms: deque[float] = deque(maxlen=60)
        self._closed: bool = False

    def publish(self, jpeg_bytes: bytes) -> None:
        now = time.perf_counter()
        with self._cond:
            if self._last_ts > 0.0:
                self._intervals_ms.append((now - self._last_ts) * 1000.0)
            self._last_ts = now
            self._frame = jpeg_bytes
            self._seq += 1
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def wait_for_frame(self, last_seq: int, timeout: float = 1.0) -> tuple[int, bytes | None]:
        with self._cond:
            if self._seq == last_seq and not self._closed:
                self._cond.wait(timeout=timeout)
            if self._closed or self._frame is None:
                return self._seq, None
            return self._seq, self._frame

    def get_latest(self) -> tuple[int, bytes | None]:
        with self._cond:
            return self._seq, self._frame

    def stats(self) -> dict[str, Any]:
        with self._cond:
            if not self._intervals_ms:
                return {"backend": self.backend, "avg_ms": 0.0, "fps": 0.0, "seq": self._seq}
            avg_ms = sum(self._intervals_ms) / len(self._intervals_ms)
            fps = (1000.0 / avg_ms) if avg_ms > 0 else 0.0
            return {
                "backend": self.backend,
                "avg_ms": round(avg_ms, 2),
                "fps": round(fps, 1),
                "seq": self._seq,
            }


def _build_ddagrab_cmd(
    ffmpeg_bin: str,
    display: str,
    displays_info: dict[str, Any],
    fps: int,
    qv: int,
) -> list[str] | None:
    """Build ffmpeg ddagrab MJPEG pipe command, or None if layout unsupported."""
    displays = displays_info["displays"]
    if not displays:
        return None

    qv = max(2, min(20, int(qv)))
    fps = max(5, min(60, int(fps)))

    if display == "all":
        if len(displays) == 1:
            filter_expr = f"ddagrab=output_idx=0:framerate={fps}:draw_mouse=1,hwdownload,format=bgra"
            return [
                ffmpeg_bin, "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", filter_expr,
                "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", str(qv), "pipe:1",
            ]
        # Horizontal stack only when heights match cleanly
        heights = {d["height"] for d in displays}
        if len(heights) != 1:
            return None
        parts = [
            f"ddagrab=output_idx={i}:framerate={fps}:draw_mouse=1,hwdownload,format=bgra[d{i}]"
            for i in range(len(displays))
        ]
        inputs = "".join(f"[d{i}]" for i in range(len(displays)))
        fc = ";".join(parts) + f";{inputs}hstack=inputs={len(displays)}[out]"
        return [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error",
            "-filter_complex", fc,
            "-map", "[out]",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", str(qv), "pipe:1",
        ]

    try:
        idx = int(display) - 1
    except ValueError:
        idx = 0
    if idx < 0 or idx >= len(displays):
        idx = 0

    filter_expr = f"ddagrab=output_idx={idx}:framerate={fps}:draw_mouse=1,hwdownload,format=bgra"
    return [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", filter_expr,
        "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", str(qv), "pipe:1",
    ]


class _BaseCaptureWorker:
    def __init__(self, display: str, fps: int, qv: int, backend: str) -> None:
        self.display = display
        self.fps = fps
        self.qv = qv
        self.hub = FrameHub(backend)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.subscribers = 0
        self.last_access = time.monotonic()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.hub.close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        raise NotImplementedError


class DXGICaptureWorker(_BaseCaptureWorker):
    """Captures directly from GPU via ffmpeg ddagrab into FrameHub."""

    def __init__(self, ffmpeg_bin: str, cmd: list[str], display: str, fps: int, qv: int) -> None:
        super().__init__(display, fps, qv, backend="DXGI")
        self._ffmpeg_bin = ffmpeg_bin
        self._cmd = cmd
        self._proc: subprocess.Popen[bytes] | None = None
        self._failed = False

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        super().stop()

    def _run(self) -> None:
        try:
            creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            self._proc = subprocess.Popen(
                self._cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                creationflags=creationflags,
            )
            assert self._proc.stdout is not None
            buf = bytearray()
            while not self._stop.is_set():
                chunk = self._proc.stdout.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    s = buf.find(b"\xff\xd8")
                    e = buf.find(b"\xff\xd9", s + 2) if s != -1 else -1
                    if s != -1 and e != -1:
                        jpg = bytes(buf[s : e + 2])
                        del buf[: e + 2]
                        self.hub.publish(jpg)
                    else:
                        if s > 0:
                            del buf[:s]
                        break
        except Exception:
            self._failed = True
        finally:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            # If DXGI died unexpectedly while still wanted, fall back smoothly to MSS
            if not self._stop.is_set():
                self.hub.backend = "MSS (fallback)"
                _mss_loop(self.display, self.fps, self.qv, self._stop, self.hub)


def _qv_to_pil_quality(qv: int) -> int:
    # ffmpeg q:v 2..20 -> PIL quality 92..40
    return max(40, min(92, int(round(98 - qv * 3.5))))


def _mss_loop(
    display: str,
    fps: int,
    qv: int,
    stop_event: threading.Event,
    hub: FrameHub,
) -> None:
    interval = 1.0 / max(5, min(60, fps))
    quality = _qv_to_pil_quality(qv)
    with mss.MSS() as sct:
        monitors = sct.monitors
        if display == "all":
            mon = monitors[0]
        else:
            try:
                idx = int(display)
            except ValueError:
                idx = 1
            mon = monitors[idx] if 1 <= idx < len(monitors) else monitors[1]
        while not stop_event.is_set():
            t0 = time.perf_counter()
            shot = sct.grab(mon)
            im = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            bio = io.BytesIO()
            im.save(bio, format="JPEG", quality=quality, subsampling=2)
            hub.publish(bio.getvalue())
            remain = interval - (time.perf_counter() - t0)
            if remain > 0:
                stop_event.wait(timeout=remain)


class MSSCaptureWorker(_BaseCaptureWorker):
    """Pure-Python MSS fallback worker (no server-side grid overlay)."""

    def __init__(self, display: str, fps: int, qv: int) -> None:
        super().__init__(display, fps, qv, backend="MSS")

    def _run(self) -> None:
        _mss_loop(self.display, self.fps, self.qv, self._stop, self.hub)


class CaptureManager:
    """Manages shared DXGI/MSS workers keyed by (display, fps, qv) with idle auto-stop."""

    def __init__(self, idle_timeout_s: float = 10.0) -> None:
        self._lock = threading.Lock()
        self._workers: dict[tuple[str, int, int], _BaseCaptureWorker] = {}
        self._idle_timeout_s = idle_timeout_s
        self._reaper_stop = threading.Event()
        self._reaper = threading.Thread(target=self._reap_loop, daemon=True)
        self._reaper.start()

    def _create_worker(self, display: str, fps: int, qv: int) -> _BaseCaptureWorker:
        ffmpeg_bin = _ffmpeg_available()
        if ffmpeg_bin is not None:
            info = get_displays()
            cmd = _build_ddagrab_cmd(ffmpeg_bin, display, info, fps, qv)
            if cmd is not None:
                worker = DXGICaptureWorker(ffmpeg_bin, cmd, display, fps, qv)
                worker.start()
                return worker
        worker = MSSCaptureWorker(display, fps, qv)
        worker.start()
        return worker

    def acquire(self, display: str = "1", fps: int = 60, qv: int = 6) -> tuple[tuple[str, int, int], FrameHub]:
        key = (str(display), max(5, min(60, int(fps))), max(2, min(20, int(qv))))
        with self._lock:
            worker = self._workers.get(key)
            if worker is None:
                worker = self._create_worker(*key)
                self._workers[key] = worker
            worker.subscribers += 1
            worker.last_access = time.monotonic()
            return key, worker.hub

    def release(self, key: tuple[str, int, int]) -> None:
        with self._lock:
            worker = self._workers.get(key)
            if worker is not None:
                worker.subscribers = max(0, worker.subscribers - 1)
                worker.last_access = time.monotonic()

    def get_frame_once(self, display: str = "1", qv: int = 6, timeout: float = 1.5) -> tuple[bytes, dict[str, Any]]:
        """Return latest frame from any matching active hub, or grab a single fast frame."""
        disp_str = str(display)
        with self._lock:
            for (d, _f, _q), worker in self._workers.items():
                if d == disp_str:
                    worker.last_access = time.monotonic()
                    _, frame = worker.hub.get_latest()
                    if frame is not None:
                        return frame, worker.hub.stats()

        # Cold single-frame grab via MSS (fast ~35ms for 1080p)
        quality = _qv_to_pil_quality(qv)
        with mss.MSS() as sct:
            monitors = sct.monitors
            if disp_str == "all":
                mon = monitors[0]
            else:
                try:
                    idx = int(disp_str)
                except ValueError:
                    idx = 1
                mon = monitors[idx] if 1 <= idx < len(monitors) else monitors[1]
            t0 = time.perf_counter()
            shot = sct.grab(mon)
            im = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            bio = io.BytesIO()
            im.save(bio, format="JPEG", quality=quality, subsampling=2)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return bio.getvalue(), {"backend": "MSS-oneshot", "avg_ms": round(elapsed_ms, 2), "fps": 0.0, "seq": 0}

    def all_stats(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"key": list(k), "subscribers": w.subscribers, **w.hub.stats()}
                for k, w in self._workers.items()
            ]

    def _reap_loop(self) -> None:
        while not self._reaper_stop.wait(timeout=2.0):
            to_stop: list[_BaseCaptureWorker] = []
            now = time.monotonic()
            with self._lock:
                for key, worker in list(self._workers.items()):
                    if worker.subscribers <= 0 and (now - worker.last_access) >= self._idle_timeout_s:
                        to_stop.append(self._workers.pop(key))
            for worker in to_stop:
                worker.stop()

    def shutdown(self) -> None:
        self._reaper_stop.set()
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            worker.stop()
