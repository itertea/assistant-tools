# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

HEX_COLOR = re.compile(r"^#?[0-9a-fA-F]{6}$")


@dataclass(frozen=True, slots=True)
class PreparedMedia:
    path: Path
    temporary: bool


def build_background_filter(background: str) -> str:
    if background == "checkerboard":
        return (
            "nullsrc=s=64x64[bgsrc];"
            "[bgsrc][0:v]scale2ref[base][media];"
            "[base]"
            "geq=r='if(eq(mod(floor(X/16)+floor(Y/16),2),0),224,176)':"
            "g='if(eq(mod(floor(X/16)+floor(Y/16),2),0),224,176)':"
            "b='if(eq(mod(floor(X/16)+floor(Y/16),2),0),224,176)',"
            "format=rgb24[bg];"
            "[bg][media]overlay=shortest=1"
        )
    if HEX_COLOR.fullmatch(background):
        color = background.removeprefix("#")
        source = f"color=c=0x{color}:s=64x64[bg]"
    else:
        raise ValueError("background must be checkerboard or a hex color like #1a2b3c")
    return f"{source};[bg][0:v]scale2ref[base][media];[base][media]overlay=shortest=1"


def prepare_media_background(path: Path, background: str | None) -> PreparedMedia:
    if background is None:
        return PreparedMedia(path=path, temporary=False)

    suffix = ".mp4" if path.suffix.lower() in {".webm", ".mov", ".mkv", ".avi", ".mp4"} else ".png"
    output = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    output.close()
    command = [
        get_ffmpeg_exe(),
        "-y",
    ]
    if path.suffix.lower() == ".webm":
        command.extend(["-c:v", "libvpx-vp9"])
    command.extend(
        [
            "-i",
            str(path),
            "-filter_complex",
            build_background_filter(background),
            "-pix_fmt",
            "yuv420p" if suffix == ".mp4" else "rgb24",
        ]
    )
    if suffix == ".mp4":
        command.extend(["-c:v", "libx264", "-an", "-movflags", "+faststart"])
    command.append(output.name)
    result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if result.returncode != 0:
        Path(output.name).unlink(missing_ok=True)
        raise RuntimeError(result.stderr.strip() or "ffmpeg background compositing failed")
    return PreparedMedia(path=Path(output.name), temporary=True)


def prepare_video_upload(path: Path) -> PreparedMedia:
    ffmpeg = get_ffmpeg_exe()
    probe = subprocess.run(
        [ffmpeg, "-i", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if "Audio:" in probe.stderr:
        return PreparedMedia(path=path, temporary=False)

    output = tempfile.NamedTemporaryFile(suffix=f"_{path.name}", delete=False)
    output.close()
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(path),
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=mono",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-shortest",
        output.name,
    ]
    result = subprocess.run(command, capture_output=True, timeout=120)
    if result.returncode != 0:
        Path(output.name).unlink(missing_ok=True)
        return PreparedMedia(path=path, temporary=False)
    return PreparedMedia(path=Path(output.name), temporary=True)
