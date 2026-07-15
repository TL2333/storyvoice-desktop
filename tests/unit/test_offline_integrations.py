from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend import sidecar
from backend.api import routes
from backend.config import Settings
from backend.main import app
from backend.providers.base import AudioResult, ProviderError, ProviderStatus
from backend.schemas.api import ExportRequest
from backend.services.cache import generation_cache_key
from backend.services.generation_service import GenerationService
from backend.services import package_service


def _registry(provider: Mock) -> Mock:
    registry = Mock()
    registry.get.return_value = provider
    return registry


def _segment() -> SimpleNamespace:
    return SimpleNamespace(
        id="segment-db-id",
        book_id="book-id",
        chapter_db_id="chapter-db-id",
        segment_id="segment-id",
        text="需要生成的文本。",
        emotion="neutral",
        emotion_intensity=0.5,
        speed=1.0,
    )


def _profile(samples: list[SimpleNamespace]) -> SimpleNamespace:
    return SimpleNamespace(
        id="profile-id",
        tts_provider="cosyvoice2",
        model_version="local",
        language="zh-CN",
        authorization_confirmed=True,
        samples=samples,
    )


def _sample(
    tmp_path: Path,
    name: str,
    *,
    authorized: bool,
    qc_status: str,
    transcript: str = "准确的参考文本。",
) -> SimpleNamespace:
    processed = tmp_path / f"{name}.wav"
    processed.write_bytes(b"local processed sample")
    return SimpleNamespace(
        id=name,
        processed_path=str(processed),
        audio_path=str(processed),
        reference_transcript=transcript,
        transcript=transcript,
        authorization_confirmed=authorized,
        qc_status=qc_status,
        source_sha256=hashlib.sha256(name.encode()).hexdigest(),
    )


def _ready_provider(tmp_path: Path) -> Mock:
    provider = Mock()
    provider.health_check.return_value = ProviderStatus(
        "cosyvoice2",
        True,
        False,
        "local",
        "cuda:0",
        status="READY",
    )
    def infer(**kwargs: object) -> AudioResult:
        output = Path(str(kwargs["output_path"]))
        output.parent.mkdir(parents=True, exist_ok=True)
        reference = Path(str(kwargs["reference_audio"]))
        output.write_bytes(f"generated from {reference.name}".encode())
        return AudioResult(
            output_path=output,
            duration_ms=500,
            sample_rate=24_000,
            provider="cosyvoice2",
            model_name="CosyVoice2-0.5B",
            model_version="local",
        )

    provider.infer.side_effect = infer
    return provider


def _generation_db() -> Mock:
    db = Mock(spec=Session)
    db.scalars.return_value = []
    db.scalar.return_value = None
    db.get.return_value = SimpleNamespace(chapter_id="chapter-1")
    return db


def test_generation_surfaces_structured_cosyvoice_health_status(
    settings: Settings,
) -> None:
    provider = Mock()
    provider.health_check.return_value = ProviderStatus(
        "cosyvoice2",
        False,
        False,
        "local",
        "cuda:0",
        "缺少 hyperpyyaml",
        status="DEPENDENCY_MISSING",
    )
    service = GenerationService(settings, _registry(provider))

    with pytest.raises(ProviderError) as captured:
        service.generate_segment(
            Mock(spec=Session),
            _segment(),
            _profile([]),
        )

    assert captured.value.code == "DEPENDENCY_MISSING"
    assert captured.value.code != "PROVIDER_UNAVAILABLE"
    provider.infer.assert_not_called()
    provider.unload.assert_called_once_with()


def test_generation_selects_only_authorized_qc_passed_sample(
    settings: Settings,
    tmp_path: Path,
) -> None:
    provider = _ready_provider(tmp_path)
    unauthorized = _sample(tmp_path, "unauthorized", authorized=False, qc_status="PASSED")
    failed_qc = _sample(tmp_path, "failed-qc", authorized=True, qc_status="FAILED")
    eligible = _sample(tmp_path, "eligible", authorized=True, qc_status="PASSED")
    profile = _profile([unauthorized, failed_qc, eligible])

    clip = GenerationService(settings, _registry(provider)).generate_segment(
        _generation_db(),
        _segment(),
        profile,
    )

    inference = provider.infer.call_args.kwargs
    assert inference["reference_audio"] == eligible.processed_path
    assert inference["reference_transcript"] == eligible.reference_transcript
    assert inference["authorization_confirmed"] is True
    provider.unload.assert_called_once_with()
    assert clip.cache_key == generation_cache_key(
        text="需要生成的文本。",
        voice_profile_id="profile-id",
        emotion="neutral",
        emotion_intensity=0.5,
        speed=1.0,
        pronunciation_version=0,
        model_name="CosyVoice2-0.5B",
        model_version="local",
        voice_sample_sha256=eligible.source_sha256,
    )


def test_generation_keeps_distinct_sample_artifacts_without_overwriting(
    settings: Settings,
    tmp_path: Path,
) -> None:
    provider = _ready_provider(tmp_path)
    first_sample = _sample(tmp_path, "first", authorized=True, qc_status="PASSED")
    second_sample = _sample(tmp_path, "second", authorized=True, qc_status="PASSED")
    profile = _profile([first_sample])
    service = GenerationService(settings, _registry(provider))
    db = _generation_db()

    first_clip = service.generate_segment(db, _segment(), profile)
    first_path = Path(first_clip.path)
    first_bytes = first_path.read_bytes()
    profile.samples = [second_sample]
    second_clip = service.generate_segment(db, _segment(), profile)
    second_path = Path(second_clip.path)

    assert first_clip.cache_key != second_clip.cache_key
    assert first_path != second_path
    assert first_path.name == f"{first_clip.cache_key}.wav"
    assert second_path.name == f"{second_clip.cache_key}.wav"
    assert first_path.read_bytes() == first_bytes
    assert second_path.read_bytes() != first_bytes


def test_failed_force_regeneration_preserves_existing_cached_wav(
    settings: Settings,
    tmp_path: Path,
) -> None:
    provider = _ready_provider(tmp_path)
    sample = _sample(tmp_path, "stable", authorized=True, qc_status="PASSED")
    service = GenerationService(settings, _registry(provider))
    db = _generation_db()
    segment = _segment()
    profile = _profile([sample])
    clip = service.generate_segment(db, segment, profile)
    output = Path(clip.path)
    original = output.read_bytes()

    def fail_after_partial_write(**kwargs: object) -> AudioResult:
        temporary = Path(str(kwargs["output_path"]))
        temporary.write_bytes(b"partial output")
        raise ProviderError("inference failed", code="INFERENCE_FAILED")

    provider.infer.side_effect = fail_after_partial_write
    with pytest.raises(ProviderError, match="inference failed"):
        service.generate_segment(db, segment, profile, force=True)

    assert output.read_bytes() == original
    assert not list(output.parent.glob(".*.tmp.wav"))


def test_generation_rejects_profile_without_an_eligible_sample(
    settings: Settings,
    tmp_path: Path,
) -> None:
    provider = _ready_provider(tmp_path)
    profile = _profile(
        [
            _sample(tmp_path, "unauthorized", authorized=False, qc_status="PASSED"),
            _sample(tmp_path, "failed-qc", authorized=True, qc_status="FAILED"),
            _sample(
                tmp_path,
                "blank-transcript",
                authorized=True,
                qc_status="PASSED",
                transcript="   ",
            ),
        ]
    )

    with pytest.raises(ProviderError) as captured:
        GenerationService(settings, _registry(provider)).generate_segment(
            _generation_db(),
            _segment(),
            profile,
        )

    assert captured.value.code == "REFERENCE_AUDIO_INVALID"
    provider.infer.assert_not_called()


def test_generate_book_unloads_provider_when_a_chapter_fails(
    settings: Settings,
    tmp_path: Path,
) -> None:
    provider = _ready_provider(tmp_path)
    service = GenerationService(settings, _registry(provider))
    failure = ProviderError("chapter failed", code="INFERENCE_FAILED")
    service._generate_chapter = Mock(side_effect=failure)  # type: ignore[method-assign]
    db = Mock(spec=Session)
    db.get.return_value = SimpleNamespace(status="ready")
    db.scalar.side_effect = [_profile([]), 0]
    db.scalars.return_value = [SimpleNamespace(id="chapter-db-id")]

    with pytest.raises(ProviderError, match="chapter failed"):
        service.generate_book(db, "book-id", "profile-id")

    provider.unload.assert_called_once_with()


@pytest.mark.parametrize("host", ["0.0.0.0", "localhost", "::1", "192.168.1.25"])
def test_settings_reject_every_host_except_exact_ipv4_loopback(
    host: str,
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="127.0.0.1"):
        Settings(
            host=host,
            workspace_root=tmp_path / "workspace",
            voicebank_root=tmp_path / "voicebank",
        )

    assert Settings(
        host="127.0.0.1",
        workspace_root=tmp_path / "workspace",
        voicebank_root=tmp_path / "voicebank",
    ).host == "127.0.0.1"


def test_sidecar_rejects_non_loopback_before_migration_or_server_start(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    migrate = Mock()
    run = Mock()
    monkeypatch.setattr(sidecar, "upgrade_database", migrate)
    monkeypatch.setattr(sidecar.uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["storyvoice-sidecar", "--host", "0.0.0.0"])

    with pytest.raises(SystemExit) as captured:
        sidecar.main()

    assert captured.value.code == 2
    assert "only accepts --host 127.0.0.1" in capsys.readouterr().err
    migrate.assert_not_called()
    run.assert_not_called()


def test_windows_bundle_includes_protocol_schemas_and_stops_sidecar() -> None:
    root = Path(__file__).resolve().parents[2]
    packaging = (root / "scripts" / "package-windows.ps1").read_text(encoding="utf-8")
    tauri_lib = (root / "desktop" / "src-tauri" / "src" / "lib.rs").read_text(
        encoding="utf-8"
    )

    assert '--add-data "protocol\\schemas;protocol\\schemas"' in packaging
    assert '--add-binary "$FFmpeg;."' in packaging
    assert '--add-binary "$FFprobe;."' in packaging
    assert "--name storyvoice-backend" in packaging
    assert "novel-voice-backend" not in packaging
    assert "tauri::RunEvent::Exit" in tauri_lib
    assert "child.kill()" in tauri_lib
    assert 'Command::new("taskkill")' in tauri_lib
    assert '.args(["/PID", &pid, "/T", "/F"])' in tauri_lib
    assert "child.pid()" in tauri_lib
    assert '.sidecar("storyvoice-backend")' in tauri_lib


def test_tauri_release_metadata_csp_and_windows_ci_are_storyvoice_only() -> None:
    root = Path(__file__).resolve().parents[2]
    tauri = json.loads(
        (root / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    package = json.loads((root / "desktop" / "package.json").read_text(encoding="utf-8"))
    workflow = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    app_source = (root / "desktop" / "src" / "App.tsx").read_text(encoding="utf-8")
    environment = (root / ".env.example").read_text(encoding="utf-8")

    assert package["name"] == "storyvoice-desktop"
    assert package["dependencies"]["@tauri-apps/api"] == "2.11.1"
    assert package["dependencies"]["@tauri-apps/plugin-dialog"] == "2.7.1"
    assert package["devDependencies"]["@tauri-apps/cli"] == "2.11.4"
    assert package["devDependencies"]["vite"] == "8.1.4"
    assert tauri["productName"] == "StoryVoice Desktop"
    assert tauri["identifier"] == "app.storyvoice.desktop"
    assert tauri["bundle"]["externalBin"] == ["binaries/storyvoice-backend"]
    assert "icons/icon.ico" in tauri["bundle"]["icon"]
    icon = root / "desktop" / "src-tauri" / "icons" / "icon.ico"
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"
    csp = tauri["app"]["security"]["csp"]
    assert "connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:8765" in csp
    assert "https:" not in csp
    assert "windows-tauri-check" in workflow
    assert "storyvoice-backend-x86_64-pc-windows-msvc.exe" in workflow
    assert "cargo check" in workflow
    assert "queryFn: api.health" in app_source
    assert "retry: true" in app_source
    assert (
        'NVS_CORS_ORIGINS=["http://127.0.0.1:1420","http://tauri.localhost"]'
        in environment
    )
    assert "http://localhost" not in environment


def test_atomic_voice_profile_import_route_is_multipart_and_keeps_split_api() -> None:
    schema = app.openapi()
    atomic = schema["paths"]["/api/voice-profiles/import"]["post"]
    split = schema["paths"]["/api/voice-profiles/{voice_profile_id}/samples"]["post"]

    assert "multipart/form-data" in atomic["requestBody"]["content"]
    assert "multipart/form-data" in split["requestBody"]["content"]
    assert "201" in atomic["responses"]


def test_windows_no_overwrite_publish_uses_atomic_rename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    temporary = tmp_path / ".book.tmp"
    destination = tmp_path / "book.aibook"
    temporary.write_bytes(b"complete package")
    monkeypatch.setattr(package_service, "IS_WINDOWS", True)

    package_service.PackageService._publish(temporary, destination, overwrite=False)

    assert destination.read_bytes() == b"complete package"
    assert not temporary.exists()


def test_export_request_and_api_enqueue_default_to_aibook() -> None:
    payload = ExportRequest()
    assert payload.package_type == "aibook"

    db = Mock(spec=Session)
    db.get.return_value = object()
    worker = Mock()
    queued = object()
    worker.enqueue.return_value = queued

    assert routes.export_book("book-id", payload, db, worker) is queued
    worker.enqueue.assert_called_once_with(
        job_type="export_book",
        book_id="book-id",
        payload={"package_type": "aibook", "output_path": None, "overwrite": False},
    )


def test_export_preflight_route_exists_and_delegates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matching = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/books/{book_id}/export/preflight"
    ]
    assert len(matching) == 1
    assert matching[0].methods == {"GET"}

    expected = {"allow_export": False, "errors": ["缺少章节音频"]}
    package_service = Mock()
    package_service.preflight.return_value = expected
    monkeypatch.setattr(routes, "PackageService", lambda: package_service)
    db = Mock(spec=Session)
    db.get.return_value = object()

    assert routes.export_preflight("book-id", db) == expected
    package_service.preflight.assert_called_once_with(db, "book-id")
