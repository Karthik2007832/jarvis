"""Configurable STT and TTS provider abstractions for Tamil, English, and Tanglish."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from backend.config import get_settings


@dataclass
class STTConfig:
    provider: str
    language_codes: list[str]
    configured: bool
    model: str


@dataclass
class TTSConfig:
    provider: str
    voice_id: str
    language: str
    configured: bool


class BaseSTTProvider(ABC):
    @abstractmethod
    def get_config(self) -> STTConfig:
        """Return runtime STT configuration."""


class BaseTTSProvider(ABC):
    @abstractmethod
    def get_config(self) -> TTSConfig:
        """Return runtime TTS configuration."""


class SarvamSTTProvider(BaseSTTProvider):
    """Sarvam AI Saaras/Saarika STT optimized for Indian Tamil, English, and Tanglish."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> STTConfig:
        return STTConfig(
            provider="sarvam",
            language_codes=["ta-IN", "en-IN"],
            configured=bool(self.api_key),
            model="saaras:v2",
        )


class DeepgramSTTProvider(BaseSTTProvider):
    """Deepgram Nova STT with multilingual / Tamil-English support."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> STTConfig:
        return STTConfig(
            provider="deepgram",
            language_codes=["ta", "en-IN"],
            configured=bool(self.api_key),
            model="nova-2",
        )


class GroqWhisperSTTProvider(BaseSTTProvider):
    """Groq Whisper STT."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> STTConfig:
        return STTConfig(
            provider="groq_whisper",
            language_codes=["ta", "en"],
            configured=bool(self.api_key),
            model="whisper-large-v3-turbo",
        )


class MockSTTProvider(BaseSTTProvider):
    def get_config(self) -> STTConfig:
        return STTConfig(
            provider="mock",
            language_codes=["ta-IN", "en-IN"],
            configured=True,
            model="mock-stt",
        )


class SarvamTTSProvider(BaseTTSProvider):
    """Sarvam AI Bulbul TTS supporting natural Tamil and Indian English."""

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> TTSConfig:
        return TTSConfig(
            provider="sarvam",
            voice_id="meera",
            language="ta-IN",
            configured=bool(self.api_key),
        )


class ElevenLabsTTSProvider(BaseTTSProvider):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> TTSConfig:
        return TTSConfig(
            provider="elevenlabs",
            voice_id="eleven_multilingual_v2",
            language="multilingual",
            configured=bool(self.api_key),
        )


class CartesiaTTSProvider(BaseTTSProvider):
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def get_config(self) -> TTSConfig:
        return TTSConfig(
            provider="cartesia",
            voice_id="sonic-multilingual",
            language="multilingual",
            configured=bool(self.api_key),
        )


class MockTTSProvider(BaseTTSProvider):
    def get_config(self) -> TTSConfig:
        return TTSConfig(
            provider="mock",
            voice_id="mock-voice",
            language="ta-IN",
            configured=True,
        )


def get_stt_provider(provider_name: str | None = None) -> BaseSTTProvider:
    """Factory returning the configured STT provider."""
    settings = get_settings()
    name = (provider_name or settings.stt_provider).lower()
    if name == "sarvam":
        return SarvamSTTProvider(settings.sarvam_api_key)
    if name == "deepgram":
        return DeepgramSTTProvider(settings.deepgram_api_key)
    if name == "groq_whisper":
        return GroqWhisperSTTProvider(settings.groq_api_key)
    return MockSTTProvider()


def get_tts_provider(provider_name: str | None = None) -> BaseTTSProvider:
    """Factory returning the configured TTS provider."""
    settings = get_settings()
    name = (provider_name or settings.tts_provider).lower()
    if name == "sarvam":
        return SarvamTTSProvider(settings.sarvam_api_key)
    if name == "elevenlabs":
        return ElevenLabsTTSProvider(settings.elevenlabs_api_key)
    if name == "cartesia":
        return CartesiaTTSProvider(settings.cartesia_api_key)
    return MockTTSProvider()
