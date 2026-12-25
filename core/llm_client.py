"""Unified async LLM client supporting Google Gemini and OpenRouter."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from config import Settings

if TYPE_CHECKING:
    from openai import AsyncOpenAI


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    raw_assistant_message: dict[str, Any] = field(default_factory=dict)


class LLMClient:
    """Lightweight API-based LLM client (zero local model RAM overhead)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncOpenAI | None = None
        self._last_call_ts: float = 0.0
        self._disabled_models: set[str] = set()

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            from openai import AsyncOpenAI

            api_key = self.settings.active_api_key
            if not api_key:
                raise RuntimeError(
                    f"API anahtarı eksik! `.env` dosyasında "
                    f"{'OPENROUTER_API_KEY' if self.settings.llm_provider == 'openrouter' else 'GEMINI_API_KEY'} "
                    f"değerini tanımlayın."
                )
            extra_headers = {}
            if self.settings.llm_provider == "openrouter":
                extra_headers = {
                    "HTTP-Referer": "https://localhost/jarvis",
                    "X-Title": "Jarvis Personal Assistant",
                }
            self._client = AsyncOpenAI(
                api_key=api_key,
                base_url=self.settings.active_base_url,
                default_headers=extra_headers or None,
                max_retries=0,
            )
        return self._client

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        use_deep_model: bool = False,
    ) -> LLMResponse:
        client = self._get_client()
        primary_model = self.settings.active_model
        deep_model = getattr(self.settings, "active_deep_model", primary_model)
        if deep_model in self._disabled_models:
            deep_model = primary_model
        chosen_model = deep_model if (use_deep_model and deep_model) else primary_model

        kwargs: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        if self.settings.llm_provider == "gemini":
            effort = "medium" if use_deep_model else self.settings.reasoning_effort
            if effort in {"minimal", "low", "medium", "high"}:
                kwargs["reasoning_effort"] = effort

        import asyncio
        import logging
        import time as _time

        _log = logging.getLogger(__name__)

        # Light burst protection without adding artificial 1.6s lag to every step
        if self.settings.llm_provider == "gemini":
            elapsed_since = _time.monotonic() - self._last_call_ts
            min_gap = 0.25
            if self._last_call_ts > 0 and elapsed_since < min_gap:
                await asyncio.sleep(min_gap - elapsed_since)
        self._last_call_ts = _time.monotonic()

        def _is_rate_limit(err: Exception) -> bool:
            txt = str(err).lower()
            return "429" in txt or "rate limit" in txt or "quota" in txt or "resource_exhausted" in txt

        def _is_transient_error(err: Exception) -> bool:
            txt = str(err).lower()
            return any(
                tok in txt
                for tok in (
                    "503",
                    "502",
                    "504",
                    "500",
                    "service unavailable",
                    "unavailable",
                    "overloaded",
                    "bad gateway",
                    "gateway timeout",
                    "internal error",
                )
            )

        response = None
        last_exc: Exception | None = None
        max_attempts = 4

        for attempt in range(max_attempts):
            try:
                response = await client.chat.completions.create(**kwargs)
                break
            except Exception as exc:
                last_exc = exc
                # 1. Strip reasoning_effort if rejected by model
                if "reasoning_effort" in kwargs and "400" in str(exc):
                    kwargs.pop("reasoning_effort", None)
                    continue
                # 2. Automatic graceful fallback from deep model to fast primary model (+ cache 404 models so we never retry them!)
                failed_model = str(kwargs.get("model") or "")
                err_low = str(exc).lower()
                is_not_found = "404" in err_low or "not found" in err_low or "does not exist" in err_low
                if failed_model != primary_model and (is_not_found or attempt == 0 or _is_rate_limit(exc)):
                    if is_not_found:
                        self._disabled_models.add(failed_model)
                        _log.warning("Model (%s) 404 verdi ve oturum boyunca devre dışı bırakıldı; doğrudan (%s) kullanılacak.", failed_model, primary_model)
                    else:
                        _log.warning("Deep model (%s) hata verdi (%s); hızlı modele (%s) geçiliyor.", failed_model, exc, primary_model)
                    kwargs["model"] = primary_model
                    kwargs.pop("reasoning_effort", None)
                    continue
                # 3. Retry with real cooldown backoff on 429 / quota rate limits (no SDK retry spam)
                if _is_rate_limit(exc) and attempt < max_attempts - 1:
                    delay = (5.0, 12.0, 22.0)[min(attempt, 2)]
                    _log.warning("429 kota/hız limiti algılandı; %.1f sn soğuma beklenip tekrar deneniyor (deneme %d/%d).", delay, attempt + 1, max_attempts)
                    await asyncio.sleep(delay)
                    continue
                # 3b. Retry transient server errors (503/502/504/500) with short backoff
                if _is_transient_error(exc) and attempt < max_attempts - 1:
                    delay = (2.0, 5.0, 10.0)[min(attempt, 2)]
                    _log.warning("Geçici sunucu hatası (%s); %.1f sn beklenip tekrar deneniyor (deneme %d/%d).", exc, delay, attempt + 1, max_attempts)
                    await asyncio.sleep(delay)
                    continue
                # 4. Try local Ollama / LM Studio fallback if cloud API fails
                local_resp = await self._try_local_fallback(kwargs)
                if local_resp is not None:
                    response = local_resp
                    break
                if _is_rate_limit(exc):
                    raise RuntimeError(
                        "API hız/kota sınırına (429) ulaşıldı. Birkaç saniye bekleyip tekrar dene "
                        "veya `.env` içinden daha yüksek limitli bir model / OpenRouter anahtarı seç."
                    ) from exc
                raise

        if response is None:
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("LLM yanıtı alınamadı.")
        choice = response.choices[0].message
        content_text = choice.content or ""

        parsed_calls: list[ToolCallRequest] = []

        if choice.tool_calls:
            for tc in choice.tool_calls:
                raw_args = tc.function.arguments or "{}"
                try:
                    args_dict = json.loads(raw_args)
                    if not isinstance(args_dict, dict):
                        args_dict = {"value": args_dict}
                except json.JSONDecodeError:
                    args_dict = {"_raw": raw_args}

                parsed_calls.append(
                    ToolCallRequest(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=args_dict,
                    )
                )

        # Preserve provider-specific fields such as Gemini 3.x `extra_content.google.thought_signature`
        raw_msg: dict[str, Any] = choice.model_dump(exclude_none=True)
        raw_msg.setdefault("role", "assistant")
        if "content" not in raw_msg and not parsed_calls:
            raw_msg["content"] = content_text

        return LLMResponse(
            content=content_text,
            tool_calls=parsed_calls,
            raw_assistant_message=raw_msg,
        )

    async def _try_local_fallback(self, kwargs: dict[str, Any]) -> Any | None:
        """Attempt OpenAI-compatible fallback against local Ollama or LM Studio when cloud API fails."""
        from openai import AsyncOpenAI
        import urllib.request

        scheme = "http"
        host = "127.0.0.1"
        candidates = [
            ("ollama", f"{scheme}://{host}:11434/api/tags", f"{scheme}://{host}:11434/v1"),
            ("lm_studio", f"{scheme}://{host}:1234/v1/models", f"{scheme}://{host}:1234/v1"),
        ]
        for name, probe_url, base_url in candidates:
            try:
                req = urllib.request.Request(probe_url, headers={"User-Agent": "JARVIS-Local-Fallback"})
                with urllib.request.urlopen(req, timeout=1.2) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                if name == "ollama":
                    models = [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
                else:
                    models = [m.get("id", "") for m in payload.get("data", []) if m.get("id")]
                if not models:
                    continue
                local_client = AsyncOpenAI(api_key="local-dummy", base_url=base_url)
                local_kwargs = {k: v for k, v in kwargs.items() if k != "reasoning_effort"}
                local_kwargs["model"] = models[0]
                return await local_client.chat.completions.create(**local_kwargs)
            except Exception:
                continue
        return None

    async def transcribe_audio(self, audio_path: Path, mime_type: str = "audio/ogg") -> str:
        """Transcribe voice messages via Gemini multimodal API (zero local Whisper RAM)."""
        if not self.settings.gemini_api_key:
            raise RuntimeError(
                "Sesli mesaj transkripsiyonu için `.env` dosyasında GEMINI_API_KEY tanımlı olmalıdır."
            )

        from google import genai
        from google.genai import types

        audio_bytes = Path(audio_path).read_bytes()

        def _sync_transcribe() -> str:
            gclient = genai.Client(api_key=self.settings.gemini_api_key)
            resp = gclient.models.generate_content(
                model=self.settings.gemini_model,
                contents=[
                    "Bu ses kaydını konuşulduğu dilde (çoğunlukla Türkçe veya İngilizce) "
                    "kelimesi kelimesine yazıya dök. Sadece transkripsiyon metnini döndür, ekstra yorum ekleme.",
                    types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            return (resp.text or "").strip()

        import asyncio

        return await asyncio.to_thread(_sync_transcribe)
