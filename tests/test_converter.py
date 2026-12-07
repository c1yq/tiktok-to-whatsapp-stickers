"""Automated tests for the WhatsApp sticker conversion engine and TikTok JSON parser."""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from backend.converter import (
    DEFAULT_PACK_NAME,
    MAX_ANIMATED_BYTES,
    MAX_STATIC_BYTES,
    WHATSAPP_SIZE,
    convert_sticker,
    get_ffmpeg_exe,
    read_whatsapp_exif,
)
from backend.tiktok_collector import extract_sticker_candidates_from_json


def _make_static_png(path: Path) -> None:
    img = Image.new("RGBA", (1200, 800), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((150, 80, 1050, 720), fill=(254, 44, 85, 255), outline=(37, 244, 238, 255), width=24)
    draw.rectangle((420, 260, 780, 540), fill=(37, 211, 102, 230))
    img.save(path, "PNG")


def _make_animated_webp(path: Path, n_frames: int = 16) -> None:
    frames = []
    for i in range(n_frames):
        img = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        x = 30 + i * 18
        draw.ellipse((x, 60, x + 120, 180), fill=(254, 44, 85, 255))
        draw.rectangle((40, 200, 360, 260), fill=(37, 244, 238, 200))
        frames.append(img)
    frames[0].save(
        path,
        "WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=80,
        loop=0,
    )


def _make_animated_gif(path: Path, n_frames: int = 12) -> None:
    frames = []
    for i in range(n_frames):
        img = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        r = 30 + i * 8
        draw.ellipse((160 - r, 160 - r, 160 + r, 160 + r), fill=(37, 211, 102, 255))
        frames.append(img)
    frames[0].save(
        path,
        "GIF",
        save_all=True,
        append_images=frames[1:],
        duration=90,
        loop=0,
        disposal=2,
    )


def _make_mp4(path: Path) -> None:
    ffmpeg = get_ffmpeg_exe()
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi",
            "-i", "testsrc=duration=1.5:size=360x240:rate=12",
            "-pix_fmt", "yuv420p",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )


def test_static_png_to_whatsapp_webp(tmp_path: Path) -> None:
    src = tmp_path / "static_test.png"
    _make_static_png(src)

    res = convert_sticker(src, tmp_path / "wa", "static_test")

    assert not res.is_animated
    assert res.whatsapp_webp_path.exists()
    assert res.whatsapp_webp_bytes <= MAX_STATIC_BYTES
    assert res.within_whatsapp_limit is True

    with Image.open(res.whatsapp_webp_path) as out:
        assert out.size == (WHATSAPP_SIZE, WHATSAPP_SIZE)
        assert out.format == "WEBP"

    exif = read_whatsapp_exif(res.whatsapp_webp_path)
    assert exif is not None
    assert exif["sticker-pack-name"] == DEFAULT_PACK_NAME


def test_animated_webp_to_whatsapp_webp(tmp_path: Path) -> None:
    src = tmp_path / "anim_sticker.webp"
    _make_animated_webp(src)

    res = convert_sticker(src, tmp_path / "wa", "anim_sticker")

    assert res.is_animated is True
    assert res.whatsapp_webp_path.exists()
    assert res.whatsapp_webp_bytes <= MAX_ANIMATED_BYTES
    assert res.within_whatsapp_limit is True

    with Image.open(res.whatsapp_webp_path) as out_webp:
        assert out_webp.size == (WHATSAPP_SIZE, WHATSAPP_SIZE)
        assert getattr(out_webp, "is_animated", False) is True
        assert getattr(out_webp, "n_frames", 1) > 1

    exif = read_whatsapp_exif(res.whatsapp_webp_path)
    assert exif is not None
    assert exif["sticker-pack-name"] == DEFAULT_PACK_NAME


def test_animated_gif_to_whatsapp_webp(tmp_path: Path) -> None:
    src = tmp_path / "funny.gif"
    _make_animated_gif(src)

    res = convert_sticker(src, tmp_path / "wa", "funny")
    assert res.is_animated is True
    assert res.whatsapp_webp_path.exists()
    assert res.whatsapp_webp_bytes <= MAX_ANIMATED_BYTES

    with Image.open(res.whatsapp_webp_path) as out_webp:
        assert out_webp.size == (WHATSAPP_SIZE, WHATSAPP_SIZE)
        assert getattr(out_webp, "is_animated", False) is True


def test_mp4_video_to_whatsapp_webp(tmp_path: Path) -> None:
    src = tmp_path / "clip.mp4"
    _make_mp4(src)

    res = convert_sticker(src, tmp_path / "wa", "clip")
    assert res.is_animated is True
    assert res.whatsapp_webp_path.exists()
    assert res.whatsapp_webp_bytes <= MAX_ANIMATED_BYTES

    with Image.open(res.whatsapp_webp_path) as out_webp:
        assert out_webp.size == (WHATSAPP_SIZE, WHATSAPP_SIZE)
        assert getattr(out_webp, "is_animated", False) is True

    exif = read_whatsapp_exif(res.whatsapp_webp_path)
    assert exif is not None


def test_extract_tiktok_sticker_json_candidates() -> None:
    sample_payload = {
        "status_code": 0,
        "favourite_sticker_list": [
            {
                "id": "1001",
                "display_name": "dancing_cat",
                "animate_url": {"url_list": ["https://p16-sign.tiktokcdn.com/sticker/cat.webp"]},
                "static_url": {"url_list": ["https://p16-sign.tiktokcdn.com/sticker/cat_static.png"]},
            },
            {
                "id": "1002",
                "display_name": "cool_frog",
                "static_url": {"url_list": ["https://p16-sign.tiktokcdn.com/sticker/frog.png"]},
            },
        ],
        "giphy_data": [
            {
                "id": "abc",
                "title": "party_gif",
                "images": {"original": {"url": "https://media.giphy.com/media/abc/giphy.gif"}},
            }
        ],
    }
    candidates = extract_sticker_candidates_from_json(sample_payload)
    urls = {c["url"] for c in candidates}
    assert "https://p16-sign.tiktokcdn.com/sticker/cat.webp" in urls
    assert "https://p16-sign.tiktokcdn.com/sticker/frog.png" in urls
    assert "https://media.giphy.com/media/abc/giphy.gif" in urls
    assert len(candidates) == 3
