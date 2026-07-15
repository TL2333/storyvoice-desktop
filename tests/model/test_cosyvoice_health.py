from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from backend.config import Settings
from backend.providers.base import ProviderError
from backend.providers.tts.cosyvoice2 import CosyVoice2Provider, CosyVoiceStatus


def _ready_probe() -> dict[str, Any]:
    return {
        "python": {"version": "3.10.20"},
        "dependencies": {
            "checked": True,
            "ok": True,
            "missing": [],
            "items": {
                "torch": {"ok": True, "version": "2.3.1+cu121"},
                "torchaudio": {"ok": True, "version": "2.3.1+cu121"},
            },
        },
        "cuda": {
            "checked": True,
            "ok": True,
            "available": True,
            "device_count": 1,
            "devices": ["test gpu"],
            "onnx_cuda_available": True,
        },
        "warnings": [],
    }


def _settings(tmp_path: Path) -> Settings:
    python = tmp_path / "env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)

    repo = tmp_path / "repo"
    for relative in CosyVoice2Provider.required_source_files:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# test source\n", encoding="utf-8")

    model = tmp_path / "model"
    for relative in CosyVoice2Provider.required_files:
        path = model / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"complete-test-file")

    return Settings(
        cosyvoice_python=python,
        cosyvoice_repo=repo,
        cosyvoice_model=model,
        workspace_root=tmp_path / "workspace",
        voicebank_root=tmp_path / "voicebank",
    )


def _provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CosyVoice2Provider:
    provider = CosyVoice2Provider(_settings(tmp_path))
    monkeypatch.setattr(provider, "_run_environment_probe", _ready_probe)
    return provider


def _valid_reference(path: Path) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24_000)
        handle.writeframes(b"\x01\x00" * 2_400)
    return path


def _fake_jsonl_worker(path: Path) -> Path:
    path.write_text(
        """\
import argparse
import json
import os
import sys
import time
import wave
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--server", action="store_true")
parser.add_argument("--repo")
parser.add_argument("--model")
parser.parse_args()
log = Path(os.environ["STORYVOICE_FAKE_WORKER_LOG"])
marker = log.with_suffix(".crashed")
with log.open("a", encoding="utf-8") as handle:
    handle.write("load\\n")
print(json.dumps({"type": "startup", "status": "READY"}), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    request_id = request.get("id")
    action = request.get("action")
    if action == "close":
        with log.open("a", encoding="utf-8") as handle:
            handle.write("close\\n")
        print(json.dumps({"id": request_id, "status": "CLOSED"}), flush=True)
        raise SystemExit(0)
    text = request["text"]
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"request:{text}\\n")
    if text == "fail":
        print(json.dumps({
            "id": request_id,
            "status": "INFERENCE_FAILED",
            "subtype": "CUDA_OOM",
            "detail": "CUDA out of memory",
        }), flush=True)
        continue
    if text == "crash-once" and not marker.exists():
        marker.write_text("crashed", encoding="utf-8")
        print(json.dumps({
            "status": "INFERENCE_FAILED",
            "subtype": "PROCESS_ERROR",
            "detail": "simulated crash",
        }), file=sys.stderr, flush=True)
        raise SystemExit(9)
    if text == "hang":
        while True:
            time.sleep(1)
    output = Path(request["output_path"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\\x01\\x00" * 2400)
    print(json.dumps({
        "id": request_id,
        "status": "READY",
        "duration_ms": 100,
        "sample_rate": 24000,
        "gpu_peak_mb": 12.5,
        "model_version": "fake-local",
    }), flush=True)
""",
        encoding="utf-8",
    )
    return path


def _fake_worker_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[CosyVoice2Provider, Path]:
    settings = _settings(tmp_path).model_copy(update={"cosyvoice_python": Path(sys.executable)})
    provider = CosyVoice2Provider(settings)
    provider.timeout_seconds = 5
    provider.startup_timeout_seconds = 5
    provider.shutdown_timeout_seconds = 2
    worker = _fake_jsonl_worker(tmp_path / "fake_worker.py")
    log = tmp_path / "worker.log"
    monkeypatch.setenv("STORYVOICE_FAKE_WORKER_LOG", str(log))
    monkeypatch.setattr(provider, "_inference_script", lambda: worker)
    monkeypatch.setattr(
        provider,
        "preflight",
        Mock(
            return_value={
                "ready": True,
                "status": CosyVoiceStatus.READY.value,
                "errors": [],
            }
        ),
    )
    return provider, log


def test_incomplete_cosyvoice_model_is_reported_not_mocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    for name in ("llm.pt", "flow.pt", "speech_tokenizer_v2.onnx"):
        (provider.settings.cosyvoice_model / name).unlink()

    result = provider.preflight()

    assert result["status"] == CosyVoiceStatus.MODEL_INCOMPLETE.value
    assert not result["ready"]
    assert result["checks"]["model"]["missing"] == [
        "llm.pt",
        "flow.pt",
        "speech_tokenizer_v2.onnx",
    ]
    assert all(error["status"] != "mock" for error in result["errors"])


def test_empty_matcha_source_is_source_missing_but_all_checks_are_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    matcha = provider.settings.cosyvoice_repo / "third_party" / "Matcha-TTS" / "matcha"
    for path in sorted(matcha.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
        else:
            path.rmdir()
    matcha.rmdir()

    result = provider.preflight()

    assert result["status"] == CosyVoiceStatus.SOURCE_MISSING.value
    assert "third_party/Matcha-TTS/matcha/__init__.py" in result["checks"]["source"]["missing"]
    assert set(result["checks"]) == {
        "source",
        "model",
        "python",
        "dependencies",
        "cuda",
        "reference_audio",
        "inference",
    }
    assert result["checks"]["model"]["ok"]
    assert result["checks"]["dependencies"]["ok"]
    assert result["checks"]["cuda"]["ok"]


def test_missing_model_directory_has_distinct_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    for path in sorted(
        provider.settings.cosyvoice_model.rglob("*"),
        key=lambda item: len(item.parts),
        reverse=True,
    ):
        if path.is_file():
            path.unlink()
        else:
            path.rmdir()
    provider.settings.cosyvoice_model.rmdir()

    result = provider.preflight()

    assert result["status"] == CosyVoiceStatus.MODEL_MISSING.value
    assert not result["checks"]["model"]["exists"]


def test_temporary_weight_is_detected_and_never_treated_as_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    (provider.settings.cosyvoice_model / "llm.pt").unlink()
    temporary = provider.settings.cosyvoice_model / "._____temp" / "llm.pt"
    temporary.parent.mkdir()
    temporary.write_bytes(b"partial")

    result = provider.preflight()

    assert result["status"] == CosyVoiceStatus.MODEL_INCOMPLETE.value
    assert "llm.pt" in result["checks"]["model"]["missing"]
    assert result["checks"]["model"]["temporary_files"] == ["._____temp/llm.pt"]
    assert any("临时文件" in warning for warning in result["warnings"])


def test_dependency_and_cuda_statuses_are_distinct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = CosyVoice2Provider(_settings(tmp_path))
    dependency_probe = _ready_probe()
    dependency_probe["dependencies"] = {
        "checked": True,
        "ok": False,
        "missing": ["hyperpyyaml", "onnxruntime"],
        "items": {},
    }
    monkeypatch.setattr(provider, "_run_environment_probe", lambda: dependency_probe)
    dependency_result = provider.preflight()
    assert dependency_result["status"] == CosyVoiceStatus.DEPENDENCY_MISSING.value
    assert dependency_result["checks"]["dependencies"]["missing"] == [
        "hyperpyyaml",
        "onnxruntime",
    ]

    cuda_probe = _ready_probe()
    cuda_probe["cuda"] = {
        "checked": True,
        "ok": False,
        "available": False,
        "device_count": 0,
        "error": "CUDA unavailable",
    }
    monkeypatch.setattr(provider, "_run_environment_probe", lambda: cuda_probe)
    cuda_result = provider.preflight()
    assert cuda_result["status"] == CosyVoiceStatus.CUDA_UNAVAILABLE.value


def test_ready_health_status_contains_structured_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)

    status = provider.health_check()

    assert status.available
    assert status.status == CosyVoiceStatus.READY.value
    assert status.checks["source"]["ok"]
    assert status.checks["model"]["ok"]
    assert status.errors == []


def test_reference_audio_and_transcript_are_validated_without_inference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    invalid = tmp_path / "reference.wav"
    invalid.write_bytes(b"not a wave")

    invalid_result = provider.preflight(
        reference_audio=invalid,
        reference_transcript="   ",
    )
    assert invalid_result["status"] == CosyVoiceStatus.REFERENCE_AUDIO_INVALID.value
    assert not invalid_result["checks"]["reference_audio"]["ok"]
    assert not invalid_result["checks"]["inference"]["attempted"]

    valid_result = provider.preflight(
        reference_audio=_valid_reference(tmp_path / "valid.wav"),
        reference_transcript="这是准确的参考文本。",
    )
    assert valid_result["status"] == CosyVoiceStatus.READY.value
    assert valid_result["checks"]["reference_audio"]["duration_ms"] == 100


def test_probe_runs_only_with_configured_child_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = CosyVoice2Provider(_settings(tmp_path))
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(_ready_probe()), "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = provider.preflight()

    assert result["status"] == CosyVoiceStatus.READY.value
    assert calls == [
        [
            str(provider.settings.cosyvoice_python),
            str(Path(__file__).resolve().parents[2] / "ai_services" / "cosyvoice2" / "probe.py"),
            "--repo",
            str(provider.settings.cosyvoice_repo),
        ]
    ]


def test_environment_probe_is_cached_but_reference_is_rechecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = CosyVoice2Provider(_settings(tmp_path))
    calls = 0

    def probe() -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return _ready_probe()

    monkeypatch.setattr(provider, "_run_environment_probe", probe)
    provider.health_check()
    valid = _valid_reference(tmp_path / "reference.wav")
    first = provider.preflight(
        reference_audio=valid,
        reference_transcript="第一次参考文本",
    )
    valid.write_bytes(b"now invalid")
    second = provider.preflight(
        reference_audio=valid,
        reference_transcript="第二次参考文本",
    )

    assert calls == 1
    assert first["status"] == CosyVoiceStatus.READY.value
    assert second["status"] == CosyVoiceStatus.REFERENCE_AUDIO_INVALID.value


def test_jsonl_worker_loads_once_for_two_requests_and_closes_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, log = _fake_worker_provider(tmp_path, monkeypatch)
    reference = _valid_reference(tmp_path / "reference.wav")

    for sequence in (1, 2):
        result = provider.synthesize(
            text=f"第{sequence}句",
            voice_profile_id="voice",
            emotion="neutral",
            emotion_intensity=0.5,
            speed=1.0,
            language="zh-CN",
            output_path=tmp_path / f"output-{sequence}.wav",
            reference_audio=reference,
            reference_transcript="测试参考文本",
            authorization_confirmed=True,
        )
        assert result.duration_ms == 100
        assert result.model_version == "fake-local"

    assert provider.loaded
    assert log.read_text(encoding="utf-8").splitlines() == [
        "load",
        "request:第1句",
        "request:第2句",
    ]
    assert provider.preflight.call_count == 1  # type: ignore[attr-defined]
    provider.unload()
    assert not provider.loaded
    assert provider._process is None
    assert log.read_text(encoding="utf-8").splitlines()[-1] == "close"


def test_jsonl_worker_forces_utf8_when_windows_codepage_is_not_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    monkeypatch.setenv("PYTHONUTF8", "0")
    provider, log = _fake_worker_provider(tmp_path, monkeypatch)
    reference = _valid_reference(tmp_path / "reference.wav")

    result = provider.synthesize(
        text="中文句子",
        voice_profile_id="voice",
        emotion="neutral",
        emotion_intensity=0.5,
        speed=1.0,
        language="zh-CN",
        output_path=tmp_path / "utf8-output.wav",
        reference_audio=reference,
        reference_transcript="准确参考文本",
        authorization_confirmed=True,
    )

    assert result.duration_ms == 100
    assert "request:中文句子" in log.read_text(encoding="utf-8")
    provider.unload()


def test_inference_process_failure_uses_structured_status_and_subtype(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, log = _fake_worker_provider(tmp_path, monkeypatch)
    reference = _valid_reference(tmp_path / "reference.wav")

    with pytest.raises(ProviderError) as captured:
        provider.synthesize(
            text="fail",
            voice_profile_id="voice",
            emotion="neutral",
            emotion_intensity=0.5,
            speed=1.0,
            language="zh-CN",
            output_path=tmp_path / "output.wav",
            reference_audio=reference,
            reference_transcript="测试参考文本",
            authorization_confirmed=True,
        )

    assert captured.value.code == CosyVoiceStatus.INFERENCE_FAILED.value
    assert captured.value.subtype == "CUDA_OOM"
    assert "CUDA out of memory" in str(captured.value)
    assert not (tmp_path / "output.wav").exists()
    assert provider.loaded
    provider.unload()
    assert log.read_text(encoding="utf-8").splitlines() == [
        "load",
        "request:fail",
        "close",
    ]


def test_crashed_worker_is_cleaned_restarted_once_and_then_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, log = _fake_worker_provider(tmp_path, monkeypatch)
    reference = _valid_reference(tmp_path / "reference.wav")

    result = provider.synthesize(
        text="crash-once",
        voice_profile_id="voice",
        emotion="neutral",
        emotion_intensity=0.5,
        speed=1.0,
        language="zh-CN",
        output_path=tmp_path / "recovered.wav",
        reference_audio=reference,
        reference_transcript="测试参考文本",
        authorization_confirmed=True,
    )

    assert result.duration_ms == 100
    assert log.read_text(encoding="utf-8").splitlines().count("load") == 2
    assert log.read_text(encoding="utf-8").splitlines().count("request:crash-once") == 2
    provider.close()
    assert provider._process is None


def test_cancel_interrupts_inflight_worker_without_waiting_for_request_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, log = _fake_worker_provider(tmp_path, monkeypatch)
    reference = _valid_reference(tmp_path / "reference.wav")
    failures: list[BaseException] = []

    def synthesize() -> None:
        try:
            provider.synthesize(
                text="hang",
                voice_profile_id="voice",
                emotion="neutral",
                emotion_intensity=0.5,
                speed=1.0,
                language="zh-CN",
                output_path=tmp_path / "cancelled.wav",
                reference_audio=reference,
                reference_transcript="准确参考文本",
                authorization_confirmed=True,
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=synthesize)
    thread.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if log.is_file() and "request:hang" in log.read_text(encoding="utf-8"):
            break
        time.sleep(0.01)
    else:
        pytest.fail("fake worker did not receive the hanging request")

    provider.cancel()
    thread.join(timeout=3)

    assert not thread.is_alive()
    assert len(failures) == 1
    assert isinstance(failures[0], ProviderError)
    assert failures[0].code == "GENERATION_CANCELLED"
    assert provider._process is None
    assert not (tmp_path / "cancelled.wav").exists()
    provider.unload()


def test_cancel_during_worker_startup_never_sends_inference_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(tmp_path, monkeypatch)
    send = Mock()

    def start_then_cancel() -> None:
        provider._cancel_event.set()

    monkeypatch.setattr(provider, "_start_worker", start_then_cancel)
    monkeypatch.setattr(provider, "_send_worker_request", send)

    with pytest.raises(ProviderError) as captured:
        provider._request_inference({"text": "不应发送"})

    assert captured.value.code == "GENERATION_CANCELLED"
    send.assert_not_called()
