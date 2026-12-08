"""Convert voice messages with the ffmpeg of Home Assistant."""

import asyncio

# what Assist pipelines take: 16 kHz, 16 bit, mono
PCM_RATE = 16000
PCM_BYTES_PER_MS = PCM_RATE * 2 // 1000


class AudioError(Exception):
    """ffmpeg failed."""


async def _ffmpeg(binary: str, args: list[str], data: bytes) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        binary,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        *args,
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate(data)
    if proc.returncode:
        raise AudioError(err.decode(errors="replace").strip())
    return out


async def to_pcm(binary: str, data: bytes) -> bytes:
    """Any audio file to raw PCM for Assist."""
    args = ["-f", "s16le", "-ac", "1", "-ar", str(PCM_RATE)]
    return await _ffmpeg(binary, args, data)


async def to_voice(binary: str, data: bytes) -> tuple[bytes, int]:
    """Any audio file to an Ogg Opus voice message and its length in ms."""
    voice = await _ffmpeg(binary, ["-c:a", "libopus", "-b:a", "32k", "-f", "ogg"], data)
    duration_ms = len(await to_pcm(binary, data)) // PCM_BYTES_PER_MS
    return voice, duration_ms
