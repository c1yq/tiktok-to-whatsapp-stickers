"""Media inspection and conversion engine for WhatsApp Stickers (.webp) and packs (.wastickers)."""
from __future__ import annotations

import io
import json
import re
import struct
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import imageio_ffmpeg
from PIL import Image, ImageSequence

WHATSAPP_SIZE = 512
MAX_STATIC_BYTES = 100 * 1024       # 100 KB WhatsApp static sticker limit
MAX_ANIMATED_BYTES = 500 * 1024     # 500 KB WhatsApp animated sticker limit
MAX_ANIMATED_DURATION_MS = 10_000   # 10 seconds WhatsApp animated sticker limit
WHATSAPP_MAX_PER_PACK = 30
TRAY_ICON_SIZE = 96

DEFAULT_PACK_NAME = "github.com/c1yq/tiktok-to-whatsapp-stickers"
DEFAULT_PUBLISHER = "c1yq"
DEFAULT_PACK_ID = "com.github.c1yq.tiktok2wa"

VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v", ".mkv"}


@dataclass
class MediaInfo:
    is_animated: bool
    width: int
    height: int
    n_frames: int
    duration_ms: int
    media_format: str


@dataclass
class ConversionResult:
    is_animated: bool
    whatsapp_webp_path: Path
    whatsapp_webp_bytes: int
    width: int = WHATSAPP_SIZE
    height: int = WHATSAPP_SIZE
    within_whatsapp_limit: bool = True


def get_ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def build_whatsapp_exif(
    pack_id: str = DEFAULT_PACK_ID,
    pack_name: str = DEFAULT_PACK_NAME,
    publisher: str = DEFAULT_PUBLISHER,
    emojis: Optional[list[str]] = None,
) -> bytes:
    """Build a WhatsApp-compliant TIFF EXIF payload containing sticker pack JSON."""
    payload = {
        "sticker-pack-id": pack_id,
        "sticker-pack-name": pack_name,
        "sticker-pack-publisher": publisher,
        "emojis": emojis or ["✨"],
    }
    json_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    exif_header = (
        bytes([
            0x49, 0x49, 0x2A, 0x00,  # Little-endian TIFF
            0x08, 0x00, 0x00, 0x00,  # Offset to first IFD
            0x01, 0x00,              # 1 directory entry
            0x41, 0x57,              # Tag 0x5741
            0x07, 0x00,              # Type: UNDEFINED
        ])
        + struct.pack("<I", len(json_bytes))
        + bytes([0x16, 0x00, 0x00, 0x00])  # Offset to JSON data (22 bytes)
    )
    return exif_header + json_bytes


def inject_exif_into_webp(webp_path: Path, exif_bytes: bytes) -> None:
    """Inject (or replace) an EXIF chunk inside a static or animated RIFF WebP file."""
    data = webp_path.read_bytes()
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError(f"Not a valid RIFF WEBP file: {webp_path}")

    chunks: list[tuple[bytes, bytes]] = []
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        payload = data[pos + 8 : pos + 8 + chunk_size]
        pos += 8 + chunk_size + (chunk_size % 2)
        if fourcc == b"EXIF":
            continue
        chunks.append((fourcc, payload))

    has_vp8x = any(fourcc == b"VP8X" for fourcc, _ in chunks)
    if has_vp8x:
        new_chunks = []
        for fourcc, payload in chunks:
            if fourcc == b"VP8X" and len(payload) >= 10:
                ba = bytearray(payload)
                ba[0] |= 0x08  # Set EXIF bit
                payload = bytes(ba)
            new_chunks.append((fourcc, payload))
        chunks = new_chunks
    else:
        with Image.open(webp_path) as im:
            w, h = im.size
            has_alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
        flags = 0x08 | (0x10 if has_alpha else 0x00)
        vp8x_payload = struct.pack("<B3s", flags, b"\x00\x00\x00")
        vp8x_payload += (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
        chunks.insert(0, (b"VP8X", vp8x_payload))

    chunks.append((b"EXIF", exif_bytes))

    body = bytearray(b"WEBP")
    for fourcc, payload in chunks:
        body.extend(fourcc)
        body.extend(struct.pack("<I", len(payload)))
        body.extend(payload)
        if len(payload) % 2 == 1:
            body.append(0)

    out = b"RIFF" + struct.pack("<I", len(body)) + bytes(body)
    webp_path.write_bytes(out)


def read_whatsapp_exif(webp_path: Path) -> Optional[dict]:
    """Read and parse WhatsApp sticker EXIF JSON from a WebP file, if present."""
    data = webp_path.read_bytes()
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        chunk_size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        payload = data[pos + 8 : pos + 8 + chunk_size]
        pos += 8 + chunk_size + (chunk_size % 2)
        if fourcc == b"EXIF" and len(payload) > 22:
            start = payload.find(b"{")
            end = payload.rfind(b"}")
            if start != -1 and end != -1 and end > start:
                return json.loads(payload[start : end + 1].decode("utf-8"))
    return None


def _probe_video_with_ffmpeg(path: Path) -> MediaInfo:
    ffmpeg = get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg, "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    stderr = proc.stderr or ""
    width, height = 512, 512
    dim_match = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
    if dim_match:
        width, height = int(dim_match.group(1)), int(dim_match.group(2))
    duration_ms = 3000
    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if dur_match:
        h, m, s = int(dur_match.group(1)), int(dur_match.group(2)), float(dur_match.group(3))
        duration_ms = int((h * 3600 + m * 60 + s) * 1000)
    return MediaInfo(
        is_animated=True,
        width=width,
        height=height,
        n_frames=max(2, int(duration_ms / 66)),
        duration_ms=duration_ms,
        media_format=path.suffix.lstrip(".").upper() or "VIDEO",
    )


def inspect_media(path: Path) -> MediaInfo:
    """Inspect an image or video file and determine if it is animated."""
    ext = path.suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return _probe_video_with_ffmpeg(path)

    try:
        with Image.open(path) as img:
            n_frames = getattr(img, "n_frames", 1)
            is_animated = bool(getattr(img, "is_animated", False) or n_frames > 1)
            duration_ms = 0
            if is_animated:
                for frame in ImageSequence.Iterator(img):
                    duration_ms += int(frame.info.get("duration", 80) or 80)
            return MediaInfo(
                is_animated=is_animated,
                width=img.width,
                height=img.height,
                n_frames=n_frames,
                duration_ms=duration_ms,
                media_format=(img.format or ext.lstrip(".")).upper(),
            )
    except Exception:
        return _probe_video_with_ffmpeg(path)


def _fit_to_square_canvas(img: Image.Image, size: int = WHATSAPP_SIZE) -> Image.Image:
    """Proportionally resize an image and center it on a transparent square RGBA canvas."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    if w == 0 or h == 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    scale = min(size / w, size / h)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = rgba.resize((new_w, new_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    offset = ((size - new_w) // 2, (size - new_h) // 2)
    canvas.paste(resized, offset, resized)
    return canvas


def _extract_pillow_frames(path: Path) -> tuple[list[Image.Image], list[int]]:
    """Extract composited RGBA frames and durations (ms) from an animated image."""
    frames: list[Image.Image] = []
    durations: list[int] = []
    total_ms = 0
    with Image.open(path) as img:
        for frame in ImageSequence.Iterator(img):
            dur = int(frame.info.get("duration", 80) or 80)
            dur = max(20, min(dur, 1000))
            if total_ms + dur > MAX_ANIMATED_DURATION_MS and len(frames) > 0:
                break
            frames.append(_fit_to_square_canvas(frame.convert("RGBA"), WHATSAPP_SIZE))
            durations.append(dur)
            total_ms += dur
    if not frames:
        raise ValueError(f"Could not extract any frames from {path}")
    return frames, durations


def _subsample_frames(
    frames: list[Image.Image], durations: list[int], target_fps: float
) -> tuple[list[Image.Image], list[int]]:
    """Subsample frames to approximately target_fps while preserving total duration."""
    if len(frames) <= 2:
        return frames, durations
    min_step_ms = 1000.0 / target_fps
    out_frames: list[Image.Image] = []
    out_durations: list[int] = []
    acc_ms = 0
    for frame, dur in zip(frames, durations):
        if not out_frames:
            out_frames.append(frame)
            out_durations.append(dur)
            acc_ms = 0
        else:
            acc_ms += dur
            if acc_ms >= min_step_ms:
                out_frames.append(frame)
                out_durations.append(acc_ms)
                acc_ms = 0
    if acc_ms > 0 and out_durations:
        out_durations[-1] += acc_ms
    return out_frames, out_durations


def _encode_animated_webp(
    frames: list[Image.Image],
    durations: list[int],
    webp_out: Path,
    exif_bytes: bytes,
) -> ConversionResult:
    """Encode RGBA frames to a WhatsApp-compliant animated WebP (<=500KB) with EXIF."""
    attempts: list[tuple[Optional[float], int]] = [
        (None, 75),
        (15.0, 60),
        (12.0, 45),
        (10.0, 35),
        (8.0, 25),
        (6.0, 15),
    ]
    for target_fps, quality in attempts:
        if target_fps is not None:
            enc_frames, enc_durations = _subsample_frames(frames, durations, target_fps)
        else:
            enc_frames, enc_durations = frames, durations

        enc_frames[0].save(
            webp_out,
            "WEBP",
            save_all=True,
            append_images=enc_frames[1:],
            duration=enc_durations,
            loop=0,
            quality=quality,
            method=4,
            minimize_size=True,
            background=(0, 0, 0, 0),
        )
        inject_exif_into_webp(webp_out, exif_bytes)
        if webp_out.stat().st_size <= MAX_ANIMATED_BYTES:
            break

    webp_size = webp_out.stat().st_size
    return ConversionResult(
        is_animated=True,
        whatsapp_webp_path=webp_out,
        whatsapp_webp_bytes=webp_size,
        within_whatsapp_limit=webp_size <= MAX_ANIMATED_BYTES,
    )


def _convert_video_to_whatsapp(
    input_path: Path,
    webp_out: Path,
    exif_bytes: bytes,
) -> ConversionResult:
    """Convert MP4/WebM/MOV video sticker to WhatsApp animated WebP (<=500KB)."""
    ffmpeg = get_ffmpeg_exe()
    base_fps = 15
    pad_filter = (
        f"fps={base_fps},format=rgba,"
        f"scale={WHATSAPP_SIZE}:{WHATSAPP_SIZE}:force_original_aspect_ratio=decrease,"
        f"pad={WHATSAPP_SIZE}:{WHATSAPP_SIZE}:(ow-iw)/2:(oh-ih)/2:color=0x00000000"
    )

    with tempfile.TemporaryDirectory(prefix="tt_vid_") as tmpdir:
        tmp = Path(tmpdir)
        subprocess.run(
            [
                ffmpeg, "-y",
                "-t", "10",
                "-i", str(input_path),
                "-vf", pad_filter,
                "-an",
                str(tmp / "frame_%05d.png"),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

        frame_files = sorted(tmp.glob("frame_*.png"))
        if not frame_files:
            raise ValueError(f"FFmpeg extracted 0 frames from {input_path}")

        frames: list[Image.Image] = []
        for frame_path in frame_files:
            with Image.open(frame_path) as im:
                frames.append(im.convert("RGBA"))
        durations = [int(round(1000 / base_fps))] * len(frames)
        return _encode_animated_webp(frames, durations, webp_out, exif_bytes)


def convert_sticker(
    input_path: Path,
    whatsapp_dir: Path,
    output_stem: str,
    pack_name: str = DEFAULT_PACK_NAME,
    publisher: str = DEFAULT_PUBLISHER,
    pack_id: str = DEFAULT_PACK_ID,
) -> ConversionResult:
    """Convert any TikTok sticker (static, animated WebP/GIF, or video) to WhatsApp WebP."""
    whatsapp_dir.mkdir(parents=True, exist_ok=True)

    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", output_stem).strip("_") or "sticker"
    webp_out = whatsapp_dir / f"{safe_stem}.webp"
    exif_bytes = build_whatsapp_exif(pack_id=pack_id, pack_name=pack_name, publisher=publisher)

    info = inspect_media(input_path)
    ext = input_path.suffix.lower()

    if ext in VIDEO_EXTENSIONS:
        return _convert_video_to_whatsapp(input_path, webp_out, exif_bytes)

    if not info.is_animated:
        with Image.open(input_path) as img:
            canvas = _fit_to_square_canvas(img, WHATSAPP_SIZE)

        for quality in (90, 80, 70, 58, 45, 32, 20, 10):
            canvas.save(
                webp_out,
                "WEBP",
                quality=quality,
                method=6,
                exif=exif_bytes,
            )
            if webp_out.stat().st_size <= MAX_STATIC_BYTES:
                break

        webp_size = webp_out.stat().st_size
        return ConversionResult(
            is_animated=False,
            whatsapp_webp_path=webp_out,
            whatsapp_webp_bytes=webp_size,
            within_whatsapp_limit=webp_size <= MAX_STATIC_BYTES,
        )

    frames, durations = _extract_pillow_frames(input_path)
    return _encode_animated_webp(frames, durations, webp_out, exif_bytes)


def _make_tray_icon_bytes(first_webp: Path) -> bytes:
    """Create a 96x96 PNG tray icon from the first frame of a sticker."""
    with Image.open(first_webp) as im:
        im.seek(0)
        tray = _fit_to_square_canvas(im.copy(), TRAY_ICON_SIZE)
    buf = io.BytesIO()
    tray.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def build_wastickers_packs(
    converted_records: list[dict],
    packs_dir: Path,
    pack_name: str = DEFAULT_PACK_NAME,
    publisher: str = DEFAULT_PUBLISHER,
) -> list[dict]:
    """Bundle converted stickers into ready-to-import .wastickers packs (max 30 each).

    WhatsApp requires static and animated stickers to live in separate packs.
    Pack title is always set to pack_name (github.com/c1yq/tiktok-to-whatsapp-stickers).
    """
    packs_dir.mkdir(parents=True, exist_ok=True)
    for old in packs_dir.glob("*.wastickers"):
        old.unlink(missing_ok=True)

    static_files = [
        Path(r["whatsapp_webp_path"])
        for r in converted_records
        if r.get("status") == "done"
        and not r.get("is_animated")
        and r.get("whatsapp_webp_path")
        and Path(r["whatsapp_webp_path"]).exists()
    ]
    animated_files = [
        Path(r["whatsapp_webp_path"])
        for r in converted_records
        if r.get("status") == "done"
        and r.get("is_animated")
        and r.get("whatsapp_webp_path")
        and Path(r["whatsapp_webp_path"]).exists()
    ]

    created: list[dict] = []

    for kind_label, files in (("Animated", animated_files), ("Static", static_files)):
        if not files:
            continue
        chunks = [
            files[i : i + WHATSAPP_MAX_PER_PACK]
            for i in range(0, len(files), WHATSAPP_MAX_PER_PACK)
        ]
        for idx, chunk in enumerate(chunks, start=1):
            file_part = f"_Part{idx}" if len(chunks) > 1 else ""
            out_path = packs_dir / f"tiktok-to-whatsapp-stickers_{kind_label}{file_part}.wastickers"

            tray_bytes = _make_tray_icon_bytes(chunk[0])
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("title.txt", pack_name.encode("utf-8"))
                zf.writestr("author.txt", publisher.encode("utf-8"))
                zf.writestr("tray.png", tray_bytes)
                for s_idx, webp_path in enumerate(chunk, start=1):
                    zf.write(webp_path, f"{s_idx}.webp")

            created.append(
                {
                    "filename": out_path.name,
                    "title": pack_name,
                    "kind": kind_label.lower(),
                    "count": len(chunk),
                    "bytes": out_path.stat().st_size,
                    "path": str(out_path),
                }
            )

    return created
