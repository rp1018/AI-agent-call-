"""Configuration for the local LiveKit Voice Agent pipeline."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class VoiceAgentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Configurable providers (default: 100% local/free)
    rp_stt_provider: str = "faster-whisper"
    rp_tts_provider: str = "piper"

    # faster-whisper settings
    rp_whisper_model: str = "base"
    rp_whisper_device: str = "cpu"
    rp_whisper_compute_type: str = "int8"
    rp_whisper_language: str = "en"

    # Piper TTS settings
    rp_piper_model_path: str = (
        r"D:\RP\RP test project\rp call\models\piper\en_US-lessac-medium.onnx"
    )
    rp_piper_config_path: str = (
        r"D:\RP\RP test project\rp call\models\piper\en_US-lessac-medium.onnx.json"
    )

    # Voice UX tuning
    rp_voice_system_hint: str = (
        "You are speaking over a live voice call. Keep spoken replies concise, "
        "natural, and free of raw markdown links or file URLs unless asked."
    )


@lru_cache
def get_voice_settings() -> VoiceAgentSettings:
    return VoiceAgentSettings()
