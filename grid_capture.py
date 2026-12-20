"""Multi-display screenshot capture with cached coordinate grid overlay."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import mss
from PIL import Image, ImageDraw, ImageFont

from input_controller import InputController

DEFAULT_CAPTURE_PATH = Path(__file__).resolve().parent / "captures" / "grid_view.png"

_DISPLAY_COLORS = [
    (0, 229, 255, 255),    # Cyan (primary / D1)
    (255, 196, 0, 255),    # Amber (D2)
    (255, 64, 180, 255),   # Magenta (D3)
    (105, 240, 174, 255),  # Mint (D4)
]

_OVERLAY_CACHE: dict[tuple[Any, ...], Image.Image] = {}
_FONT_CACHE: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None
    for name in ("consola.ttf", "arial.ttf", "segoeui.ttf"):
        try:
            font = ImageFont.truetype(name, size)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    _FONT_CACHE[size] = font
    return font


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fg: tuple[int, int, int, int],
    bg: tuple[int, int, int, int] = (12, 16, 24, 200),
    pad_x: int = 4,
    pad_y: int = 2,
) -> tuple[int, int, int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x, y = xy
    rect = (x, y, x + tw + pad_x * 2, y + th + pad_y * 2)
    draw.rounded_rectangle(rect, radius=3, fill=bg)
    draw.text((x + pad_x - bbox[0], y + pad_y - bbox[1]), text, font=font, fill=fg)
    return rect


def _overlay_cache_key(displays_info: dict[str, Any], grid_step: int) -> tuple[Any, ...]:
    virt = displays_info["virtual"]
    virt_key = (virt["left"], virt["top"], virt["width"], virt["height"])
    disp_key = tuple(
        (d["index"], d["left"], d["top"], d["width"], d["height"], bool(d["is_primary"]))
        for d in displays_info["displays"]
    )
    return (virt_key, disp_key, grid_step)


def _build_static_grid_overlay(displays_info: dict[str, Any], grid_step: int) -> Image.Image:
    """Build (or retrieve from cache) the static RGBA grid overlay for the display layout."""
    key = _overlay_cache_key(displays_info, grid_step)
    cached = _OVERLAY_CACHE.get(key)
    if cached is not None:
        return cached

    virt = displays_info["virtual"]
    vleft, vtop = virt["left"], virt["top"]
    vwidth, vheight = virt["width"], virt["height"]
    minor_step = max(10, grid_step // 2)

    overlay = Image.new("RGBA", (vwidth, vheight), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_header = _load_font(13)
    font_label = _load_font(10)
    font_node = _load_font(9)

    for idx, d in enumerate(displays_info["displays"]):
        color = _DISPLAY_COLORS[idx % len(_DISPLAY_COLORS)]
        r, g, b, _ = color
        major_line = (r, g, b, 115)
        minor_line = (255, 255, 255, 42)
        node_fg = (r, g, b, 210)

        dx0 = d["left"] - vleft
        dy0 = d["top"] - vtop
        dx1 = dx0 + d["width"] - 1
        dy1 = dy0 + d["height"] - 1

        # Minor grid lines (clipped to this display)
        for lx in range(minor_step, d["width"], minor_step):
            if lx % grid_step == 0:
                continue
            px = dx0 + lx
            draw.line([(px, dy0), (px, dy1)], fill=minor_line, width=1)
        for ly in range(minor_step, d["height"], minor_step):
            if ly % grid_step == 0:
                continue
            py = dy0 + ly
            draw.line([(dx0, py), (dx1, py)], fill=minor_line, width=1)

        # Major grid lines
        for lx in range(0, d["width"], grid_step):
            px = dx0 + lx
            draw.line([(px, dy0), (px, dy1)], fill=major_line, width=1)
        for ly in range(0, d["height"], grid_step):
            py = dy0 + ly
            draw.line([(dx0, py), (dx1, py)], fill=major_line, width=1)

        # Display border
        draw.rectangle([dx0, dy0, dx1, dy1], outline=color, width=3)

        # Header badge at bottom-left (above taskbar) so browser tabs stay visible
        primary_tag = " [PRIMARY]" if d["is_primary"] else ""
        header = (
            f"Display {d['index']} | {d['width']}x{d['height']} | "
            f"Origin ({d['left']},{d['top']}){primary_tag}"
        )
        _draw_pill(draw, (dx0 + 10, dy1 - 68), header, font_header, fg=color, bg=(10, 14, 22, 225), pad_x=8, pad_y=4)

        # Axis coordinate labels along top edge (X values in virtual coordinates)
        for lx in range(grid_step, d["width"], grid_step):
            vx = d["left"] + lx
            _draw_pill(
                draw,
                (dx0 + lx + 3, dy0 + 4),
                str(vx),
                font_label,
                fg=(255, 255, 255, 240),
                bg=(12, 16, 24, 195),
            )

        # Axis coordinate labels along left edge (Y values in virtual coordinates)
        for ly in range(grid_step, d["height"], grid_step):
            vy = d["top"] + ly
            _draw_pill(
                draw,
                (dx0 + 8, dy0 + ly + 3),
                str(vy),
                font_label,
                fg=(255, 255, 255, 240),
                bg=(12, 16, 24, 195),
            )

        # Subtle intersection (X:Y) labels spaced cleanly to avoid clutter
        node_step = grid_step * 2 if grid_step <= 100 else grid_step
        for ly in range(node_step, d["height"], node_step):
            for lx in range(node_step, d["width"], node_step):
                vx = d["left"] + lx
                vy = d["top"] + ly
                _draw_pill(
                    draw,
                    (dx0 + lx + 4, dy0 + ly + 4),
                    f"{vx}:{vy}",
                    font_node,
                    fg=node_fg,
                    bg=(12, 16, 24, 150),
                    pad_x=3,
                    pad_y=1,
                )

    if len(_OVERLAY_CACHE) >= 8:
        _OVERLAY_CACHE.clear()
    _OVERLAY_CACHE[key] = overlay
    return overlay


def _draw_cursor(
    img: Image.Image,
    displays_info: dict[str, Any],
    cursor_pos: tuple[int, int],
    origin: tuple[int, int] | None = None,
) -> None:
    if origin is None:
        virt = displays_info["virtual"]
        ox, oy = virt["left"], virt["top"]
    else:
        ox, oy = origin
    img_w, img_h = img.size
    cx = cursor_pos[0] - ox
    cy = cursor_pos[1] - oy
    if not (0 <= cx < img_w and 0 <= cy < img_h):
        return

    draw = ImageDraw.Draw(img, "RGBA")
    cross_color = (255, 60, 60, 240)
    arm = 18
    draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=cross_color, width=2)
    draw.line([(cx - arm, cy), (cx + arm, cy)], fill=cross_color, width=2)
    draw.line([(cx, cy - arm), (cx, cy + arm)], fill=cross_color, width=2)
    label_x = cx + 14 if cx + 120 < img_w else cx - 100
    label_y = cy + 14 if cy + 32 < img_h else cy - 28
    _draw_pill(
        draw,
        (label_x, label_y),
        f"CURSOR {cursor_pos[0]}:{cursor_pos[1]}",
        _load_font(10),
        fg=(255, 220, 220, 255),
        bg=(150, 20, 20, 220),
    )


def overlay_grid_on_jpeg(
    jpeg_bytes: bytes,
    displays_info: dict[str, Any],
    display: str = "1",
    grid_step: int = 100,
    cursor_pos: tuple[int, int] | None = None,
    quality: int = 82,
) -> bytes:
    """Burn a coordinate grid and cursor crosshair onto an encoded JPEG frame for Vision LLMs."""
    img = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
    virt = displays_info["virtual"]

    if str(display).lower() == "all":
        origin_x, origin_y = virt["left"], virt["top"]
        crop_box = (0, 0, virt["width"], virt["height"])
    else:
        target = next(
            (d for d in displays_info["displays"] if str(d["index"]) == str(display)),
            displays_info["displays"][0],
        )
        dx0 = target["left"] - virt["left"]
        dy0 = target["top"] - virt["top"]
        origin_x, origin_y = target["left"], target["top"]
        crop_box = (dx0, dy0, dx0 + target["width"], dy0 + target["height"])

    if grid_step > 0:
        clamped = max(25, min(1000, int(grid_step)))
        overlay = _build_static_grid_overlay(displays_info, clamped)
        overlay_crop = overlay.crop(crop_box)
        if overlay_crop.size != img.size:
            overlay_crop = overlay_crop.resize(img.size, Image.Resampling.BILINEAR)
        img.paste(overlay_crop, (0, 0), overlay_crop)

    if cursor_pos is None:
        cursor_pos = InputController().get_cursor_pos()

    crop_w = crop_box[2] - crop_box[0]
    crop_h = crop_box[3] - crop_box[1]
    if (crop_w, crop_h) != img.size and crop_w > 0 and crop_h > 0:
        sx = img.size[0] / crop_w
        sy = img.size[1] / crop_h
        mapped_cursor = (
            int(round((cursor_pos[0] - origin_x) * sx)),
            int(round((cursor_pos[1] - origin_y) * sy)),
        )
        # Draw directly in image coords when scaled
        _draw_cursor_scaled(img, mapped_cursor, cursor_pos)
    else:
        _draw_cursor(img, displays_info, cursor_pos, origin=(origin_x, origin_y))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality), subsampling=2)
    return buf.getvalue()


def _draw_cursor_scaled(
    img: Image.Image,
    img_xy: tuple[int, int],
    real_xy: tuple[int, int],
) -> None:
    cx, cy = img_xy
    img_w, img_h = img.size
    if not (0 <= cx < img_w and 0 <= cy < img_h):
        return
    draw = ImageDraw.Draw(img, "RGBA")
    cross_color = (255, 60, 60, 240)
    arm = 18
    draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=cross_color, width=2)
    draw.line([(cx - arm, cy), (cx + arm, cy)], fill=cross_color, width=2)
    draw.line([(cx, cy - arm), (cx, cy + arm)], fill=cross_color, width=2)
    label_x = cx + 14 if cx + 120 < img_w else cx - 100
    label_y = cy + 14 if cy + 32 < img_h else cy - 28
    _draw_pill(
        draw,
        (label_x, label_y),
        f"CURSOR {real_xy[0]}:{real_xy[1]}",
        _load_font(10),
        fg=(255, 220, 220, 255),
        bg=(150, 20, 20, 220),
    )


def render_frame(
    displays_info: dict[str, Any],
    grid_step: int = 100,
    cursor_pos: tuple[int, int] | None = None,
    sct: mss.MSS | None = None,
) -> Image.Image:
    """Capture a fast desktop frame with optional cached grid overlay and cursor crosshair."""
    virt = displays_info["virtual"]
    monitor = {
        "left": virt["left"],
        "top": virt["top"],
        "width": virt["width"],
        "height": virt["height"],
    }

    if sct is not None:
        shot = sct.grab(monitor)
        base = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    else:
        with mss.MSS() as local_sct:
            shot = local_sct.grab(monitor)
            base = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    if grid_step > 0:
        clamped = max(25, min(1000, int(grid_step)))
        overlay = _build_static_grid_overlay(displays_info, clamped)
        base.paste(overlay, (0, 0), overlay)

    if cursor_pos is None:
        cursor_pos = InputController().get_cursor_pos()
    _draw_cursor(base, displays_info, cursor_pos)
    return base


def capture_grid_image(
    displays_info: dict[str, Any],
    grid_step: int = 100,
    save_path: Path | str | None = DEFAULT_CAPTURE_PATH,
    cursor_pos: tuple[int, int] | None = None,
) -> tuple[Image.Image, Path | None]:
    """Capture the virtual desktop, overlay the cached coordinate grid, and save PNG."""
    combined = render_frame(displays_info, grid_step=grid_step, cursor_pos=cursor_pos)

    out_path: Path | None = None
    if save_path is not None:
        out_path = Path(save_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() in (".jpg", ".jpeg"):
            combined.save(out_path, format="JPEG", quality=80, subsampling=2)
        else:
            combined.save(out_path, format="PNG")

    return combined, out_path
