from pathlib import Path

from backend.config import Settings
from backend.providers.tts.cosyvoice2 import CosyVoice2Provider


def test_incomplete_cosyvoice_model_is_reported_not_mocked(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.touch()
    repo = tmp_path / "repo"
    (repo / "cosyvoice").mkdir(parents=True)
    model = tmp_path / "model"
    model.mkdir()
    (model / "cosyvoice2.yaml").touch()
    settings = Settings(
        cosyvoice_python=python,
        cosyvoice_repo=repo,
        cosyvoice_model=model,
        workspace_root=tmp_path / "workspace",
        voicebank_root=tmp_path / "voicebank",
    )
    status = CosyVoice2Provider(settings).health_check()
    assert not status.available
    assert "llm.pt" in status.detail

