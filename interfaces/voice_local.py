"""Low-latency robotic J.A.R.V.I.S. voice DSP, pipelined TTS, and smart-VAD microphone listener."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import tempfile
import threading
import wave
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np

from config import Settings
from core.agent import JarvisAgent

logger = logging.getLogger(__name__)

_AUDIO_LOCK = threading.Lock()
_TTS_CANCEL_EVENT = threading.Event()
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def stop_speaking() -> None:
    """Interrupt any ongoing JARVIS voice playback immediately."""
    _TTS_CANCEL_EVENT.set()
    try:
        import sounddevice as sd

        sd.stop()
    except Exception:
        pass


def _chime(freq: int = 880, duration_ms: int = 110) -> None:
    if os.name == "nt":
        try:
            import winsound

            winsound.Beep(freq, duration_ms)
        except Exception:
            pass


def play_hud_sfx(kind: str = "wake") -> None:
    """Synthesize and play crisp futuristic JARVIS HUD tones via numpy + sounddevice."""
    try:
        import sounddevice as sd

        sr = 24000
        if kind == "wake":
            notes = [(523.25, 0.045), (783.99, 0.045), (1046.5, 0.08)]
        elif kind == "done":
            notes = [(783.99, 0.04), (987.77, 0.065)]
        elif kind == "alert":
            notes = [(440.0, 0.06), (349.23, 0.08)]
        else:
            notes = [(660.0, 0.045)]

        segments: list[np.ndarray] = []
        for freq, dur in notes:
            t = np.linspace(0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
            env = np.sin(np.pi * t / dur) ** 0.7
            wave_sig = (0.75 * np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(2 * np.pi * (freq * 2) * t)) * env
            segments.append(wave_sig)

        audio = np.concatenate(segments) * 0.20
        stereo = np.column_stack([audio, audio]).astype(np.float32)
        with _AUDIO_LOCK:
            sd.play(stereo, samplerate=sr, blocking=True)
    except Exception:
        _chime(920 if kind == "wake" else 680, 80)


def apply_jarvis_voice_fx(samples: np.ndarray, sample_rate: int = 24000, preset: str = "jarvis") -> np.ndarray:
    """Apply real-time AI/robotic DSP chain (comms EQ, subtle ring carrier, metallic comb resonator)."""
    if samples.ndim == 2:
        mono = samples.mean(axis=1).astype(np.float32)
    else:
        mono = samples.astype(np.float32)

    if samples.dtype == np.int16:
        mono /= 32768.0

    preset = (preset or "jarvis").strip().lower()
    if preset == "natural":
        peak = float(np.max(np.abs(mono))) or 1.0
        out = (mono / max(peak, 1.0)) * 0.92
        return np.column_stack([out, out]).astype(np.float32)

    from scipy.signal import butter, sosfilt

    n = len(mono)
    t = np.arange(n, dtype=np.float32) / float(sample_rate)

    if preset == "robot":
        low_cut, high_cut = 190.0, 5200.0
        ring_freq, ring_depth = 78.0, 0.26
        comb_delays = [(0.0045, 0.34), (0.0092, 0.22), (0.015, -0.14)]
    else:
        low_cut, high_cut = 135.0, 6800.0
        ring_freq, ring_depth = 58.0, 0.12
        comb_delays = [(0.0055, 0.23), (0.0115, -0.14), (0.0185, 0.08)]

    nyq = sample_rate * 0.5
    sos = butter(3, [low_cut / nyq, min(high_cut / nyq, 0.95)], btype="bandpass", output="sos")
    filtered = sosfilt(sos, mono).astype(np.float32)

    carrier = (1.0 - ring_depth) + ring_depth * np.sin(2.0 * np.pi * ring_freq * t)
    modulated = filtered * carrier

    wet = modulated.copy()
    for delay_sec, gain in comb_delays:
        d = int(delay_sec * sample_rate)
        if 0 < d < n:
            wet[d:] += modulated[:-d] * gain

    saturated = np.tanh(wet * 1.35)
    peak = float(np.max(np.abs(saturated))) or 1.0
    norm = (saturated / peak) * 0.90

    right = norm.copy()
    haas = int(0.0018 * sample_rate)
    if 0 < haas < n:
        right[haas:] = norm[haas:] * 0.92 + norm[:-haas] * 0.08

    return np.column_stack([norm, right]).astype(np.float32)


def _decode_mp3_and_fx_sync(mp3_path: Path, fx_preset: str) -> tuple[np.ndarray, int]:
    import pygame

    with _AUDIO_LOCK:
        pygame.mixer.init(frequency=24000, size=-16, channels=2)
        try:
            snd = pygame.mixer.Sound(str(mp3_path))
            arr = pygame.sndarray.array(snd)
            freq = pygame.mixer.get_init()[0] or 24000
        finally:
            pygame.mixer.quit()

    processed = apply_jarvis_voice_fx(arr, sample_rate=freq, preset=fx_preset)
    return processed, freq


def _play_pcm_sync(processed: np.ndarray, freq: int) -> None:
    import sounddevice as sd

    if _TTS_CANCEL_EVENT.is_set():
        return
    with _AUDIO_LOCK:
        if _TTS_CANCEL_EVENT.is_set():
            return
        sd.play(processed, samplerate=freq, blocking=True)


def _split_sentences(text: str, max_chunk_chars: int = 200) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(text) if p.strip()]
    if not parts:
        return [text[:max_chunk_chars]]
    merged: list[str] = []
    cur = ""
    for p in parts:
        if not cur:
            cur = p
        elif len(cur) + len(p) + 1 <= max_chunk_chars:
            cur = f"{cur} {p}"
        else:
            merged.append(cur)
            cur = p
    if cur:
        merged.append(cur)
    return merged


def clean_text_for_speech(text: str, max_chars: int = 750) -> str:
    """Strip markdown, code blocks, URLs, emojis and noisy symbols for natural Turkish TTS."""
    import re

    s = str(text or "")
    # Remove fenced code blocks completely
    s = re.sub(r"```[\s\S]*?```", " kod bloğu atlandı. ", s)
    # Convert markdown links [label](url) -> label
    s = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", s)
    # Remove bare URLs
    s = re.sub(r"https?://\S+", "", s)
    # Remove inline code backticks & markdown formatting
    s = s.replace("`", "").replace("**", "").replace("*", "").replace("__", "").replace("#", "")
    # Remove leading bullet/table symbols
    s = re.sub(r"^\s*[-•|>]+\s*", "", s, flags=re.MULTILINE)
    s = s.replace("|", ", ")
    # Collapse whitespace & clamp length cleanly at word boundary
    s = " ".join(s.split())
    if len(s) > max_chars:
        s = s[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return s.strip()


async def _synth_sentence_pcm(sentence: str, voice: str, fx_preset: str) -> tuple[np.ndarray, int]:
    import edge_tts

    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
        tmp_path = Path(tmp.name)

    try:
        rate = "+8%" if fx_preset in {"jarvis", "robot"} else "+4%"
        pitch = "-4Hz" if fx_preset in {"jarvis", "robot"} else "+0Hz"
        communicate = edge_tts.Communicate(sentence, voice, rate=rate, pitch=pitch)
        await communicate.save(str(tmp_path))
        return await asyncio.to_thread(_decode_mp3_and_fx_sync, tmp_path, fx_preset)
    finally:
        tmp_path.unlink(missing_ok=True)


async def speak_text(
    text: str,
    voice: str = "tr-TR-AhmetNeural",
    fx_preset: str = "natural",
    on_speaking: Callable[[bool], None] | None = None,
) -> None:
    """Speak text with pipelined sentence synthesis using natural neural Turkish voice."""
    clean = clean_text_for_speech(text, max_chars=750)
    if not clean:
        return

    _TTS_CANCEL_EVENT.clear()
    if on_speaking:
        on_speaking(True)

    try:
        sentences = _split_sentences(clean)
        # Pipeline: start synthesizing next sentence while current plays!
        next_task: asyncio.Task[tuple[np.ndarray, int]] | None = asyncio.create_task(
            _synth_sentence_pcm(sentences[0], voice, fx_preset)
        )

        for idx in range(len(sentences)):
            if _TTS_CANCEL_EVENT.is_set():
                if next_task:
                    next_task.cancel()
                break
            assert next_task is not None
            pcm, freq = await next_task

            if idx + 1 < len(sentences) and not _TTS_CANCEL_EVENT.is_set():
                next_task = asyncio.create_task(_synth_sentence_pcm(sentences[idx + 1], voice, fx_preset))
            else:
                next_task = None

            await asyncio.to_thread(_play_pcm_sync, pcm, freq)
        return
    except Exception as exc:
        logger.debug("edge-tts/DSP playback failed, falling back to pyttsx3: %s", exc)
    finally:
        if on_speaking:
            on_speaking(False)

    if _TTS_CANCEL_EVENT.is_set():
        return

    try:
        import pyttsx3

        def _offline_tts() -> None:
            engine = pyttsx3.init()
            engine.setProperty("rate", 185)
            engine.say(clean)
            engine.runAndWait()

        await asyncio.to_thread(_offline_tts)
    except Exception as exc:
        logger.warning("Offline TTS failed: %s", exc)


class LocalVoiceInterface:
    """Low-latency microphone listener with trailing-silence VAD (no PyAudio needed)."""

    def __init__(
        self,
        settings: Settings,
        agent: JarvisAgent,
        on_state_change: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.agent = agent
        self.on_state_change = on_state_change
        self._running = False
        self._trigger_event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _set_state(self, state: str) -> None:
        if self.on_state_change:
            try:
                self.on_state_change(state)
            except Exception:
                pass

    def _record_until_silence_sync(
        self,
        max_wait_start: float = 3.2,
        max_speech_sec: float = 9.0,
        silence_tail_sec: float = 0.68,
        sample_rate: int = 16000,
        rms_threshold: float = 0.011,
    ) -> bytes | None:
        """Stream 100ms chunks, start on speech, and stop immediately after trailing silence."""
        import sounddevice as sd

        chunk_samples = int(sample_rate * 0.1)  # 100ms frames
        preroll: deque[np.ndarray] = deque(maxlen=3)  # keep 300ms before speech onset
        captured: list[np.ndarray] = []

        started = False
        silent_chunks = 0
        max_silent_chunks = max(2, int(silence_tail_sec / 0.1))
        max_wait_chunks = int(max_wait_start / 0.1)
        max_speech_chunks = int(max_speech_sec / 0.1)

        with sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk_samples) as stream:
            for idx in range(max_wait_chunks + max_speech_chunks):
                if not self._running and idx > 1:
                    # Allow one-shot button clicks when _running is False
                    pass
                data, _ = stream.read(chunk_samples)
                frame = data.copy().reshape(-1)
                rms = float(np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2)))

                if not started:
                    preroll.append(frame)
                    if rms >= rms_threshold:
                        started = True
                        captured.extend(preroll)
                        silent_chunks = 0
                    elif idx >= max_wait_chunks:
                        return None
                else:
                    captured.append(frame)
                    if rms < rms_threshold * 0.75:
                        silent_chunks += 1
                        if silent_chunks >= max_silent_chunks:
                            break
                    else:
                        silent_chunks = 0
                    if len(captured) >= max_speech_chunks:
                        break

        if not captured:
            return None

        pcm = np.concatenate(captured)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm.tobytes())
        return buf.getvalue()

    def _recognize_wav_sync(self, wav_bytes: bytes) -> str:
        import speech_recognition as sr

        recognizer = sr.Recognizer()
        with sr.AudioFile(io.BytesIO(wav_bytes)) as source:
            audio_data = recognizer.record(source)
        try:
            return recognizer.recognize_google(audio_data, language=self.settings.voice_language)
        except sr.UnknownValueError:
            return ""
        except Exception as exc:
            logger.warning("STT error: %s", exc)
            return ""

    def _listen_once_sync(self, max_wait: float = 3.5, min_rms: float = 0.008) -> str:
        wav_bytes = self._record_until_silence_sync(
            max_wait_start=max_wait,
            rms_threshold=max(0.006, min_rms),
        )
        if not wav_bytes:
            return ""
        return self._recognize_wav_sync(wav_bytes)

    async def _speak(self, text: str) -> None:
        await speak_text(
            text,
            voice=self.settings.tts_voice,
            fx_preset=self.settings.voice_fx_preset,
            on_speaking=lambda sp: self._set_state("speaking" if sp else "idle"),
        )

    async def _handle_spoken_command(self, text: str) -> None:
        if not text:
            self._set_state("idle")
            return
        print(f"\n🎙️ [Sesli Komut]: {text}")
        await asyncio.to_thread(play_hud_sfx, "ack")
        self._set_state("thinking")
        try:
            result = await self.agent.run(
                user_input=text,
                session_id="local_voice",
                approval_notifier=None,
            )
            print(f"🤖 [J.A.R.V.I.S. ({result.elapsed_seconds}s)]: {result.reply}")
            await self._speak(result.reply)
        except Exception:
            logger.exception("Voice agent error")
            await self._speak("Üzgünüm efendim, işlem sırasında bir hata oluştu.")
        finally:
            self._set_state("idle")

    async def run(self) -> None:
        self._running = True
        self._loop = asyncio.get_running_loop()
        self._trigger_event = asyncio.Event()

        await asyncio.to_thread(play_hud_sfx, "wake")
        await self._speak("Jarvis ses sistemleri çevrimiçi, efendim.")

        if self.settings.voice_trigger_mode == "hotkey":
            try:
                import keyboard

                keyboard.add_hotkey(
                    self.settings.voice_hotkey,
                    lambda: self._loop.call_soon_threadsafe(self._trigger_event.set)
                    if self._loop and self._trigger_event
                    else None,
                )
                print(f"🎙️ Yerel sesli mod hazır. Konuşmak için `{self.settings.voice_hotkey}` tuşlarına basın.")
            except Exception as exc:
                logger.error("Kısayol tuşu kaydedilemedi: %s", exc)
                return

            while self._running:
                await self._trigger_event.wait()
                if not self._running:
                    break
                self._trigger_event.clear()
                stop_speaking()
                self._set_state("listening")
                await asyncio.to_thread(play_hud_sfx, "wake")
                text = await asyncio.to_thread(self._listen_once_sync, 4.0, 0.008)
                await self._handle_spoken_command(text)
        else:
            wake = self.settings.voice_wakeword
            print(f"🎙️ Yerel uyandırma kelimesi modu aktif: '{wake}' diyerek seslenin.")
            while self._running:
                heard = await asyncio.to_thread(self._listen_once_sync, 2.2, 0.012)
                if heard and wake in heard.lower():
                    stop_speaking()
                    self._set_state("listening")
                    await asyncio.to_thread(play_hud_sfx, "wake")
                    cleaned = heard.lower().replace(wake, "", 1).strip(" ,.!?")
                    if not cleaned:
                        await self._speak("Efendim?")
                        self._set_state("listening")
                        cleaned = await asyncio.to_thread(self._listen_once_sync, 4.0, 0.008)
                    await self._handle_spoken_command(cleaned)
                await asyncio.sleep(0.03)

    def stop(self) -> None:
        self._running = False
        stop_speaking()
        if self._trigger_event:
            self._trigger_event.set()
