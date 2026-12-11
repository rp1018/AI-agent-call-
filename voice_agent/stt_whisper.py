"""Local faster-whisper STT plugin for livekit-agents 1.9.x."""

from __future__ import annotations

import asyncio
import uuid

import numpy as np
from faster_whisper import WhisperModel
from livekit import rtc
from livekit.agents import APIConnectOptions, NOT_GIVEN, NotGivenOr, stt
from livekit.agents.utils import AudioBuffer


def _audio_buffer_to_float32_16k(buffer: AudioBuffer) -> np.ndarray:
    """Convert LiveKit AudioBuffer (AudioFrame or list[AudioFrame]) to 16kHz mono float32."""
    frames = buffer if isinstance(buffer, list) else [buffer]
    if not frames:
        return np.zeros(0, dtype=np.float32)

    combined = rtc.combine_audio_frames(frames) if len(frames) > 1 else frames[0]
    pcm = np.frombuffer(combined.data, dtype=np.int16).astype(np.float32) / 32768.0
    if combined.num_channels > 1:
        pcm = pcm.reshape(-1, combined.num_channels).mean(axis=1)

    if combined.sample_rate != 16000 and len(pcm) > 0:
        duration = len(pcm) / float(combined.sample_rate)
        target_len = max(1, int(round(duration * 16000)))
        old_idx = np.linspace(0, len(pcm) - 1, num=len(pcm))
        new_idx = np.linspace(0, len(pcm) - 1, num=target_len)
        pcm = np.interp(new_idx, old_idx, pcm).astype(np.float32)

    return pcm


class FasterWhisperSTT(stt.STT):
    """Local, zero-cost Speech-to-Text using faster-whisper."""

    def __init__(
        self,
        *,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
    ):
        super().__init__(
            capabilities=stt.STTCapabilities(streaming=False, interim_results=False)
        )
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._language = language
        self._model: WhisperModel | None = None

    @property
    def model(self) -> str:
        return self._model_size

    @property
    def provider(self) -> str:
        return "faster-whisper-local"

    def _ensure_model(self) -> WhisperModel:
        if self._model is None:
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=self._compute_type,
            )
        return self._model

    def _transcribe_sync(self, audio: np.ndarray, lang: str) -> str:
        if len(audio) < 800:  # < 50ms of audio
            return ""
        model = self._ensure_model()
        segments, _ = model.transcribe(
            audio,
            language=lang,
            beam_size=1,
            vad_filter=False,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        lang = language if language is not NOT_GIVEN else self._language
        audio = _audio_buffer_to_float32_16k(buffer)
        try:
            text = await asyncio.to_thread(self._transcribe_sync, audio, lang)
        except Exception as exc:
            raise RuntimeError(f"faster-whisper transcription failed: {exc}") from exc

        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            request_id=str(uuid.uuid4()),
            alternatives=[
                stt.SpeechData(
                    language=lang,
                    text=text,
                    confidence=0.9 if text else 0.0,
                )
            ],
        )
