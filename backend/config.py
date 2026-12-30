"""Centralized application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings with safe defaults for local development."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application & Security
    app_name: str = "JARVIS"
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"
    default_timezone: str = "Asia/Kolkata"

    api_secret_key: str = "dev-secret-key-change-in-production"
    jarvis_api_token: str = "dev-jarvis-token"
    auth_enabled: bool = True

    # Database (SQLite default; PostgreSQL/Supabase via DATABASE_URL)
    database_url: str = "sqlite:///./jarvis.db"

    # Groq LLM
    groq_api_key: Optional[str] = None
    groq_model: str = "llama-3.3-70b-versatile"
    groq_temperature: float = 0.2

    # LiveKit Agents
    livekit_url: Optional[str] = None
    livekit_api_key: Optional[str] = None
    livekit_api_secret: Optional[str] = None
    livekit_sip_trunk_id: Optional[str] = None

    # STT & TTS
    stt_provider: str = "sarvam"
    tts_provider: str = "sarvam"
    sarvam_api_key: Optional[str] = None
    deepgram_api_key: Optional[str] = None
    elevenlabs_api_key: Optional[str] = None
    cartesia_api_key: Optional[str] = None

    # Telephony (AgentRing Open-Source Self-Hosted Calling)
    telephony_provider: str = "agentring"
    agentring_relay_url: str = "http://localhost:8080"
    agentring_api_key: Optional[str] = None
    gemini_api_key: Optional[str] = None
    agentring_voice_provider: str = "gemini"
    agentring_voice_name: str = "Aoede"
    agentring_cli_path: str = "agentring"
    agentring_call_timeout_seconds: int = 60
    public_base_url: str = "http://localhost:8000"

    # User & Safety Defaults
    default_user_name: str = "User"
    default_user_phone: str = "+910000000000"
    default_language: str = "tanglish"
    call_consent_default: bool = False
    quiet_hours_start: str = "22:00"
    quiet_hours_end: str = "07:00"
    max_calls_per_day: int = 5
    min_call_interval_minutes: int = 15
    max_call_retries: int = 2
    retry_delay_minutes: int = 10

    # Permission-Controlled Integrations
    calendar_integration_enabled: bool = False
    google_calendar_credentials_file: Optional[str] = None
    email_integration_enabled: bool = False
    smtp_host: Optional[str] = None
    smtp_port: int = 587
    smtp_username: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_from_email: Optional[str] = None


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
