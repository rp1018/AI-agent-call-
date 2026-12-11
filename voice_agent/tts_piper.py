"""Local Piper TTS plugin for livekit-agents 1.9.x."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from livekit.agents import APIConnectOptions, tts
from piper_tts import PiperVoice


class PiperTTS(tts.TTS):
    """Local, zero-cost Text-to-Speech using Piper ONNX models."""

    def __init__(
        self,
        *,
        model_path: str | Path,
        config_path: str | Path | None = None,
        sample_rate: int = 22050,
    ):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=sample_rate,
            num_channels=1,
        )
        self._model_path = Path(model_path)
        self._config_path = Path(config_path) if config_path else None
        self._voice: PiperVoice | None = None

    @property
    def model(self) -> str:
        return self._model_path.stem

    @property
    def provider(self) -> str:
        return "piper-local"

    def _ensure_voice(self) -> PiperVoice:
        if self._voice is None:
            if not self._model_path.exists():
                raise FileNotFoundError(
                    f"Piper voice model not found: {self._model_path}"
                )
            self._voice = PiperVoice.load(
                self._model_path,
                config_path=self._config_path,
                use_cuda=False,
            )
            self._sample_rate = self._voice.config.sample_rate
        return self._voice

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = APIConnectOptions(),
    ) -> tts.ChunkedStream:
        return _PiperChunkedStream(tts=self, input_text=text, conn_options=conn_options)


class _PiperChunkedStream(tts.ChunkedStream):
    def __init__(
        self,
        *,
        tts: PiperTTS,
        input_text: str,
        conn_options: APIConnectOptions,
    ):
        super().__init__(tts=tts, input_text=input_text, conn_options=conn_options)
        self._piper_tts = tts

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        voice = await asyncio.to_thread(self._piper_tts._ensure_voice)
        req_id = str(uuid.uuid4())
        output_emitter.initialize(
            request_id=req_id,
            sample_rate=voice.config.sample_rate,
            num_channels=1,
            mime_type="audio/pcm",
        )

        text = self._input_text.strip()
        if not text:
            output_emitter.flush()
            return

        def _synth_chunks() -> list[bytes]:
            return [chunk.audio_int16_bytes for chunk in voice.synthesize(text)]

        pcm_chunks = await asyncio.to_thread(_synth_chunks)
        for pcm in pcm_chunks:
            if pcm:
                output_emitter.push(pcm)
        output_emitter.flush()
