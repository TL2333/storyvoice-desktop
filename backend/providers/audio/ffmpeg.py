from __future__ import annotations

import json
import math
import shutil
import subprocess
import wave
from array import array
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.providers.base import BaseProvider, ProviderError, ProviderStatus


class FFmpegAudioProvider(BaseProvider):
    name = "ffmpeg"
    version = "system"

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(timeout_seconds=300)
        self.settings = settings or get_settings()

    def health_check(self) -> ProviderStatus:
        binary = shutil.which(self.settings.ffmpeg_path)
        if not binary:
            return ProviderStatus(self.name, False, False, self.version, self.device, "未找到 FFmpeg")
        proc = subprocess.run([binary, "-version"], capture_output=True, text=True, check=False)
        first = proc.stdout.splitlines()[0] if proc.stdout else ""
        return ProviderStatus(self.name, proc.returncode == 0, False, first, self.device)

    def infer(self, **kwargs: Any) -> Any:
        return self.convert(**kwargs)

    def convert(self, source: Path, output: Path) -> Path:
        output.parent.mkdir(parents=True, exist_ok=True)
        command = [
            self.settings.ffmpeg_path,
            "-y",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-c:a",
            "pcm_s16le",
            str(output),
        ]
        self._run(command)
        return output

    def duration_ms(self, path: Path) -> int:
        command = [
            self.settings.ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
        if proc.returncode != 0:
            raise ProviderError(proc.stderr.strip(), code="FFPROBE_FAILED")
        return round(float(json.loads(proc.stdout)["format"]["duration"]) * 1000)

    def encode_m4a(self, source_wav: Path, output: Path, duration_ms: int) -> Path:
        output.parent.mkdir(parents=True, exist_ok=True)
        fade_out = max(0.0, duration_ms / 1000 - 0.03)
        filters = f"loudnorm=I=-18:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.02,afade=t=out:st={fade_out:.3f}:d=0.03"
        command = [
            self.settings.ffmpeg_path,
            "-y",
            "-i",
            str(source_wav),
            "-af",
            filters,
            "-ar",
            "48000",
            "-ac",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output),
        ]
        self._run(command)
        return output

    def concatenate_wav(
        self,
        clips: list[tuple[Path, int, int]],
        output: Path,
    ) -> tuple[int, list[tuple[int, int]]]:
        if not clips:
            raise ProviderError("章节没有可拼接音频", code="EMPTY_CHAPTER_AUDIO")
        output.parent.mkdir(parents=True, exist_ok=True)
        first_params: tuple[int, int, int] | None = None
        cursor_frames = 0
        ranges: list[tuple[int, int]] = []
        output_wave: wave.Wave_write | None = None
        try:
            output_wave = wave.open(str(output), "wb")
            for clip_path, pause_before_ms, pause_after_ms in clips:
                with wave.open(str(clip_path), "rb") as source:
                    params = (source.getnchannels(), source.getsampwidth(), source.getframerate())
                    if first_params is None:
                        first_params = params
                        output_wave.setnchannels(params[0])
                        output_wave.setsampwidth(params[1])
                        output_wave.setframerate(params[2])
                    elif params != first_params:
                        raise ProviderError("句级 WAV 参数不一致", code="AUDIO_FORMAT_MISMATCH")
                    channels, sample_width, sample_rate = params
                    silent_frame = b"\x00" * channels * sample_width
                    before_frames = round(sample_rate * pause_before_ms / 1000)
                    after_frames = round(sample_rate * pause_after_ms / 1000)
                    output_wave.writeframes(silent_frame * before_frames)
                    cursor_frames += before_frames
                    start = round(cursor_frames / sample_rate * 1000)
                    frame_count = source.getnframes()
                    output_wave.writeframes(source.readframes(frame_count))
                    cursor_frames += frame_count
                    end = round(cursor_frames / sample_rate * 1000)
                    ranges.append((start, end))
                    output_wave.writeframes(silent_frame * after_frames)
                    cursor_frames += after_frames
        finally:
            if output_wave is not None:
                output_wave.close()
        assert first_params is not None
        duration_ms = round(cursor_frames / first_params[2] * 1000)
        return duration_ms, ranges

    def quality_check(self, path: Path) -> list[str]:
        errors: list[str] = []
        if not path.is_file() or path.stat().st_size == 0:
            return ["音频文件为空"]
        try:
            duration = self.duration_ms(path)
            if duration <= 0:
                errors.append("音频时长为零")
        except (ProviderError, ValueError, KeyError):
            errors.append("无法读取音频时长")
        if path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path), "rb") as handle:
                    if handle.getsampwidth() != 2:
                        return errors
                    samples = array("h", handle.readframes(handle.getnframes()))
                    if not samples:
                        errors.append("音频没有采样")
                        return errors
                    peak = max(abs(sample) for sample in samples)
                    clipping_ratio = sum(abs(sample) >= 32760 for sample in samples) / len(samples)
                    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
                    if clipping_ratio > 0.001:
                        errors.append("检测到削波")
                    if rms < 50:
                        errors.append("音量异常低或全静音")
                    silence_threshold = 160
                    longest = current = 0
                    for sample in samples:
                        if abs(sample) < silence_threshold:
                            current += 1
                            longest = max(longest, current)
                        else:
                            current = 0
                    channel_frames = longest / max(handle.getnchannels(), 1)
                    if channel_frames / handle.getframerate() > 5:
                        errors.append("连续静音超过 5 秒")
                    if peak == 0 and "音量异常低或全静音" not in errors:
                        errors.append("音量异常低或全静音")
            except (wave.Error, OSError):
                errors.append("WAV 文件损坏")
        return errors

    def _run(self, command: list[str]) -> None:
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("FFmpeg 操作超时", code="TIMEOUT", retryable=True) from exc
        if proc.returncode != 0:
            raise ProviderError(proc.stderr.strip()[-2000:], code="FFMPEG_FAILED")
