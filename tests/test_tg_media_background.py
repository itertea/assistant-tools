# pyright: reportMissingTypeStubs=false

from __future__ import annotations

from pathlib import Path
import subprocess
from types import SimpleNamespace

from imageio_ffmpeg import get_ffmpeg_exe
import pytest

from assistant_tools.tg import media_background
from assistant_tools.tg.media_background import build_background_filter, prepare_media_background


def test_checkerboard_filter_composites_alpha_media() -> None:
    filter_graph = build_background_filter("checkerboard")

    assert "geq=" in filter_graph
    assert "overlay=shortest=1" in filter_graph


def test_solid_color_filter_composites_requested_background() -> None:
    filter_graph = build_background_filter("#1a2b3c")

    assert "color=c=0x1a2b3c" in filter_graph
    assert "overlay=shortest=1" in filter_graph


def test_invalid_background_is_rejected() -> None:
    with pytest.raises(ValueError, match="checkerboard or a hex color"):
        build_background_filter("red")


def test_no_background_keeps_original_media_path(tmp_path: Path) -> None:
    source = tmp_path / "transparent.png"
    source.write_bytes(b"source")

    prepared = prepare_media_background(source, None)

    assert prepared.path == source
    assert prepared.temporary is False


def test_silent_audio_conversion_uses_prepared_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared_video = tmp_path / "checkerboard.mp4"
    prepared_video.write_bytes(b"video")
    commands: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> SimpleNamespace:
        commands.append(command)
        if len(commands) == 1:
            return SimpleNamespace(returncode=1, stderr="no audio stream")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(media_background, "get_ffmpeg_exe", lambda: "ffmpeg")
    monkeypatch.setattr(media_background.subprocess, "run", fake_run)

    upload = media_background.prepare_video_upload(prepared_video)

    assert commands[0] == ["ffmpeg", "-i", str(prepared_video)]
    assert commands[1][3] == str(prepared_video)
    assert upload.path != prepared_video
    assert upload.temporary is True
    upload.path.unlink(missing_ok=True)


def test_checkerboard_keeps_fixed_sixteen_pixel_tiles(tmp_path: Path) -> None:
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / "transparent.png"
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black@0.0:s=128x64,format=rgba",
            "-frames:v",
            "1",
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    prepared = prepare_media_background(source, "checkerboard")
    try:
        raw = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(prepared.path),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-frames:v",
                "1",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout
    finally:
        prepared.path.unlink(missing_ok=True)

    assert raw[15 * 3 : 16 * 3] != raw[16 * 3 : 17 * 3]


@pytest.mark.parametrize(
    ("extension", "codec", "expected_suffix"),
    [
        (".webp", ["-c:v", "libwebp", "-lossless", "1"], ".png"),
        (".webm", ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p"], ".mp4"),
    ],
)
def test_named_transparent_formats_flatten_to_solid_background(
    tmp_path: Path,
    extension: str,
    codec: list[str],
    expected_suffix: str,
) -> None:
    ffmpeg = get_ffmpeg_exe()
    source = tmp_path / f"transparent{extension}"
    duration = ["-t", "1"] if extension == ".webm" else ["-frames:v", "1"]
    subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black@0.0:s=64x64:r=1,format=rgba",
            *duration,
            *codec,
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    prepared = prepare_media_background(source, "#1a2b3c")
    try:
        raw = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(prepared.path),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-frames:v",
                "1",
                "-",
            ],
            check=True,
            capture_output=True,
        ).stdout
    finally:
        prepared.path.unlink(missing_ok=True)

    assert prepared.path.suffix == expected_suffix
    assert tuple(raw[:3]) == pytest.approx((26, 43, 60), abs=3)
