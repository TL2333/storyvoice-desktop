import pytest
from pydantic import ValidationError

from backend.schemas.api import VoiceProfileCreate


def test_cosyvoice_profile_requires_authorization_and_reference() -> None:
    with pytest.raises(ValidationError):
        VoiceProfileCreate(
            source_type="authorized_audio",
            tts_provider="cosyvoice2",
            authorization_confirmed=False,
        )


def test_mock_profile_is_explicit() -> None:
    profile = VoiceProfileCreate(source_type="synthetic_mock", tts_provider="mock")
    assert profile.source_type == "synthetic_mock"
    assert not profile.authorization_confirmed

