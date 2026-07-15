import wave
from pathlib import Path

from backend.config import Settings
from backend.providers.audio.ffmpeg import FFmpegAudioProvider


def write_silence(path: Path) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\0\0" * 24000)


def test_quality_check_detects_empty_and_silent_audio(tmp_path: Path) -> None:
    provider = FFmpegAudioProvider(Settings(workspace_root=tmp_path, voicebank_root=tmp_path))
    assert "音频文件为空" in provider.quality_check(tmp_path / "missing.wav")
    silent = tmp_path / "silent.wav"
    write_silence(silent)
    errors = provider.quality_check(silent)
    assert "音量异常低或全静音" in errors

