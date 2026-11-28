"""LLM / embedding providers.

One interface, several backends, all over plain HTTPS (no vendor SDK churn):

  gemini             Google Gemini API (generateContent / batchEmbedContents)
  openai             OpenAI API
  openrouter         OpenRouter (OpenAI-compatible gateway to many models)
  openai_compatible  Any OpenAI-compatible server — e.g. a self-hosted Hebrew model
                     such as Dicta-LM served by vLLM inside your own cloud region
  anthropic          Anthropic Messages API (Claude)
  cohere             Cohere v2 (chat, embed, rerank)
  ollama             Local Ollama (development)

Contract (all providers):
  * ``generate_text`` / ``generate_json`` accept a separate ``system`` prompt, so
    untrusted document text never sits in the same string as our instructions.
  * Failures RAISE ``AIProviderError`` (callers / the resilient router decide what
    to do). Nothing returns placeholder text or zero vectors.
  * Embeddings must come back with exactly ``EMBEDDING_DIM`` dimensions. Providers
    that support it are asked for that size (Matryoshka models); a model with a
    different native size is a configuration error — vectors are never truncated
    or zero-padded, which would silently destroy retrieval quality.
  * HTTP clients are reused per event loop; 429/5xx/timeouts are retried with
    exponential backoff + jitter, honouring ``Retry-After``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

EMBEDDING_DIMENSION = 768  # pgvector column size (document_chunks.embedding)


# ── Errors ────────────────────────────────────────────────────────────────
class AIProviderError(Exception):
    """A provider call failed (network, HTTP error, malformed response)."""

    retryable: bool = False


class AIRateLimited(AIProviderError):
    retryable = True


class AITransientError(AIProviderError):
    retryable = True


class AIConfigError(AIProviderError):
    """Misconfiguration (missing key/model, wrong embedding size). Not retryable."""


# ── Config helpers ────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _dotenv_values() -> Dict[str, str]:
    """Values from the repo-root .env without mutating os.environ."""
    try:
        from dotenv import dotenv_values

        path = Path(__file__).resolve().parents[3] / ".env"
        return {k: v for k, v in dotenv_values(path).items() if v is not None} if path.exists() else {}
    except Exception:
        return {}


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        value = _dotenv_values().get(name, default)
    return (value or "").strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)) or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)) or default)
    except ValueError:
        return default


def _strip_to_json(text: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object from model output (tolerates code fences / leading prose)."""
    if not text:
        return None
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.S)
    if fence:
        cleaned = fence.group(1)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


JSON_SYSTEM_SUFFIX = "\n\nRespond with a single valid JSON object only. No markdown, no commentary."


# ── Base provider ─────────────────────────────────────────────────────────
class BaseAIProvider:
    name: str = "base"
    supports_embeddings: bool = True

    def __init__(self) -> None:
        self.active = False
        self.model: str = ""
        self.embedding_model: str = ""
        self.embedding_dimension = _env_int("EMBEDDING_DIM", EMBEDDING_DIMENSION)
        self.timeout_s = _env_float("AI_HTTP_TIMEOUT_SECONDS", 60.0)
        self.max_retries = max(0, min(_env_int("AI_HTTP_MAX_RETRIES", 2), 8))
        self.default_temperature = _env_float("AI_DEFAULT_TEMPERATURE", 0.2)
        self.default_max_tokens = _env_int("AI_MAX_OUTPUT_TOKENS", 4096)
        self._clients: Dict[int, httpx.AsyncClient] = {}
        self.last_usage: Dict[str, int] = {}

    # Back-compat alias used by telemetry helpers.
    @property
    def model_name(self) -> str:
        return self.model

    # ── HTTP plumbing ──────────────────────────────────────────────────
    def _client(self) -> httpx.AsyncClient:
        loop_id = id(asyncio.get_running_loop())
        client = self._clients.get(loop_id)
        if client is None or client.is_closed:
            # Celery runs each task in a fresh event loop; drop clients of dead loops.
            if len(self._clients) > 8:
                self._clients.clear()
            client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_s, connect=10.0))
            self._clients[loop_id] = client
        return client

    def _headers(self) -> Dict[str, str]:
        return {"Content-Type": "application/json"}

    async def _post(self, url: str, payload: Dict[str, Any], *, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = await self._client().post(url, json=payload, headers=headers or self._headers())
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = AITransientError(f"{self.name}: {type(exc).__name__}")
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError as exc:
                        raise AIProviderError(f"{self.name}: invalid JSON response") from exc
                if resp.status_code in (401, 403):
                    raise AIConfigError(f"{self.name}: authentication failed ({resp.status_code})")
                if resp.status_code == 429:
                    last_exc = AIRateLimited(f"{self.name}: rate limited")
                elif resp.status_code >= 500:
                    last_exc = AITransientError(f"{self.name}: server error {resp.status_code}")
                else:
                    detail = resp.text[:300].replace("\n", " ")
                    raise AIProviderError(f"{self.name}: HTTP {resp.status_code}: {detail}")
                retry_after = resp.headers.get("retry-after")
                if retry_after and attempt < self.max_retries:
                    try:
                        await asyncio.sleep(min(30.0, float(retry_after)))
                        continue
                    except ValueError:
                        pass
            if attempt < self.max_retries:
                await asyncio.sleep(min(20.0, 0.8 * (2**attempt)) + random.uniform(0, 0.4))
        raise last_exc or AIProviderError(f"{self.name}: request failed")

    def _check_vector(self, vector: Optional[List[float]]) -> List[float]:
        if not vector:
            raise AIProviderError(f"{self.name}: empty embedding")
        if len(vector) != self.embedding_dimension:
            raise AIConfigError(
                f"{self.name}: embedding model '{self.embedding_model}' returned {len(vector)} dimensions; "
                f"the index expects {self.embedding_dimension}. Choose a model that supports "
                f"{self.embedding_dimension}-dim output (e.g. gemini-embedding-001, text-embedding-3-*) "
                "or migrate the vector column and re-embed."
            )
        if all(abs(float(v)) < 1e-12 for v in vector):
            raise AIProviderError(f"{self.name}: zero embedding")
        return [float(v) for v in vector]

    def _require_active(self, what: str = "model") -> None:
        if not self.active:
            raise AIConfigError(f"{self.name}: provider not configured ({what})")

    # ── Public API (overridden) ────────────────────────────────────────
    async def generate_text(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        raise NotImplementedError

    async def generate_json(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        temperature: Optional[float] = 0.0,
        max_tokens: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return a dict, or None when the model's output is not a JSON object."""
        text = await self.generate_text(
            prompt,
            system=(system or "") + JSON_SYSTEM_SUFFIX,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        parsed = _strip_to_json(text)
        if parsed is None:
            logger.warning("%s returned non-JSON output (%d chars)", self.name, len(text or ""))
        return parsed

    async def generate_embeddings(self, texts: List[str], input_type: str = "search_document") -> List[List[float]]:
        raise AIConfigError(f"{self.name}: embeddings not supported")

    async def generate_embedding(self, text: str, input_type: str = "search_document") -> List[float]:
        vectors = await self.generate_embeddings([text], input_type=input_type)
        return vectors[0]


# ── Gemini ────────────────────────────────────────────────────────────────
class GeminiProvider(BaseAIProvider):
    name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self) -> None:
        super().__init__()
        self.api_key = _env("GEMINI_API_KEY")
        self.model = _env("GEMINI_MODEL", "gemini-2.5-flash")
        self.embedding_model = _env("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").removeprefix("models/")
        self.embedding_dimension = _env_int("GEMINI_EMBEDDING_DIM", self.embedding_dimension)
        self.active = bool(self.api_key and self.model)

    def _headers(self) -> Dict[str, str]:
        return {"Content-Type": "application/json", "x-goog-api-key": self.api_key}

    async def _generate(self, prompt: str, *, system, temperature, max_tokens, json_mode: bool) -> str:
        self._require_active("GEMINI_API_KEY / GEMINI_MODEL")
        config: Dict[str, Any] = {
            "temperature": self.default_temperature if temperature is None else temperature,
            "maxOutputTokens": max_tokens or self.default_max_tokens,
        }
        if json_mode:
            config["responseMimeType"] = "application/json"
        payload: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": config,
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        data = await self._post(f"{self.BASE_URL}/models/{self.model}:generateContent", payload)
        usage = data.get("usageMetadata") or {}
        self.last_usage = {
            "input_tokens": int(usage.get("promptTokenCount") or 0),
            "output_tokens": int(usage.get("candidatesTokenCount") or 0),
        }
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise AIProviderError(f"gemini: empty response ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(part.get("text", "") for part in parts).strip()

    async def generate_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> str:
        return await self._generate(prompt, system=system, temperature=temperature, max_tokens=max_tokens, json_mode=False)

    async def generate_json(self, prompt, *, system=None, temperature=0.0, max_tokens=None):
        text = await self._generate(
            prompt, system=(system or "") + JSON_SYSTEM_SUFFIX, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        return _strip_to_json(text)

    async def generate_embeddings(self, texts: List[str], input_type: str = "search_document") -> List[List[float]]:
        if not self.api_key or not self.embedding_model:
            raise AIConfigError("gemini: embeddings not configured")
        task_type = "RETRIEVAL_QUERY" if input_type == "search_query" else "RETRIEVAL_DOCUMENT"
        out: List[List[float]] = []
        for i in range(0, len(texts), 100):  # API batch limit
            batch = texts[i : i + 100]
            payload = {
                "requests": [
                    {
                        "model": f"models/{self.embedding_model}",
                        "content": {"parts": [{"text": t or " "}]},
                        "taskType": task_type,
                        "outputDimensionality": self.embedding_dimension,
                    }
                    for t in batch
                ]
            }
            data = await self._post(f"{self.BASE_URL}/models/{self.embedding_model}:batchEmbedContents", payload)
            embeddings = data.get("embeddings") or []
            if len(embeddings) != len(batch):
                raise AIProviderError("gemini: embedding count mismatch")
            out.extend(self._check_vector(e.get("values")) for e in embeddings)
        return out


# ── OpenAI-compatible (OpenAI, OpenRouter, vLLM/self-hosted, ...) ─────────
class OpenAICompatibleProvider(BaseAIProvider):
    name = "openai_compatible"
    env_prefix = "OPENAI_COMPAT"
    default_base_url = ""

    def __init__(self) -> None:
        super().__init__()
        p = self.env_prefix
        self.base_url = (_env(f"{p}_BASE_URL", self.default_base_url) or self.default_base_url).rstrip("/")
        self.api_key = _env(f"{p}_API_KEY")
        self.model = _env(f"{p}_MODEL")
        self.embedding_model = _env(f"{p}_EMBEDDING_MODEL")
        self.embedding_dimension = _env_int(f"{p}_EMBEDDING_DIM", self.embedding_dimension)
        # Only models that support it accept "dimensions" (e.g. text-embedding-3-*).
        self.send_dimensions = _env(f"{p}_EMBEDDING_SEND_DIMENSIONS", "true").lower() in {"1", "true", "yes"}
        self.json_mode = _env(f"{p}_JSON_MODE", "true").lower() in {"1", "true", "yes"}
        self.active = bool(self.base_url and self.model and (self.api_key or self._allow_no_key()))

    def _allow_no_key(self) -> bool:
        return self.name == "openai_compatible"  # self-hosted servers may not use keys

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _chat(self, prompt, *, system, temperature, max_tokens, json_mode: bool) -> str:
        self._require_active(f"{self.env_prefix}_BASE_URL / _MODEL / _API_KEY")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.default_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.default_max_tokens,
        }
        if json_mode and self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = await self._post(f"{self.base_url}/chat/completions", payload)
        usage = data.get("usage") or {}
        self.last_usage = {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        }
        try:
            return (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise AIProviderError(f"{self.name}: unexpected response shape") from exc

    async def generate_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> str:
        return await self._chat(prompt, system=system, temperature=temperature, max_tokens=max_tokens, json_mode=False)

    async def generate_json(self, prompt, *, system=None, temperature=0.0, max_tokens=None):
        text = await self._chat(
            prompt, system=(system or "") + JSON_SYSTEM_SUFFIX, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        return _strip_to_json(text)

    async def generate_embeddings(self, texts: List[str], input_type: str = "search_document") -> List[List[float]]:
        if not (self.base_url and self.embedding_model):
            raise AIConfigError(f"{self.name}: embedding model not configured")
        out: List[List[float]] = []
        for i in range(0, len(texts), 96):
            batch = [t or " " for t in texts[i : i + 96]]
            payload: Dict[str, Any] = {"model": self.embedding_model, "input": batch}
            if self.send_dimensions:
                payload["dimensions"] = self.embedding_dimension
            data = await self._post(f"{self.base_url}/embeddings", payload)
            rows = sorted(data.get("data") or [], key=lambda r: r.get("index", 0))
            if len(rows) != len(batch):
                raise AIProviderError(f"{self.name}: embedding count mismatch")
            out.extend(self._check_vector(r.get("embedding")) for r in rows)
        return out


class OpenAIProvider(OpenAICompatibleProvider):
    name = "openai"
    env_prefix = "OPENAI"
    default_base_url = "https://api.openai.com/v1"


class OpenRouterProvider(OpenAICompatibleProvider):
    name = "openrouter"
    env_prefix = "OPENROUTER"
    default_base_url = "https://openrouter.ai/api/v1"

    def _headers(self) -> Dict[str, str]:
        headers = super()._headers()
        app_url, app_name = _env("OPENROUTER_APP_URL"), _env("OPENROUTER_APP_NAME")
        if app_url:
            headers["HTTP-Referer"] = app_url
        if app_name:
            headers["X-Title"] = app_name
        return headers


# ── Anthropic (Claude) ────────────────────────────────────────────────────
class AnthropicProvider(BaseAIProvider):
    name = "anthropic"
    supports_embeddings = False
    BASE_URL = "https://api.anthropic.com/v1"

    def __init__(self) -> None:
        super().__init__()
        self.api_key = _env("ANTHROPIC_API_KEY")
        self.model = _env("ANTHROPIC_MODEL")  # set explicitly to the model id chosen by evaluation
        self.active = bool(self.api_key and self.model)

    def _headers(self) -> Dict[str, str]:
        return {"Content-Type": "application/json", "x-api-key": self.api_key, "anthropic-version": "2023-06-01"}

    async def generate_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> str:
        self._require_active("ANTHROPIC_API_KEY / ANTHROPIC_MODEL")
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or self.default_max_tokens,
            "temperature": self.default_temperature if temperature is None else temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            payload["system"] = system
        data = await self._post(f"{self.BASE_URL}/messages", payload)
        usage = data.get("usage") or {}
        self.last_usage = {
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
        }
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()


# ── Cohere v2 ─────────────────────────────────────────────────────────────
class CohereProvider(BaseAIProvider):
    name = "cohere"
    BASE_URL = "https://api.cohere.com/v2"

    def __init__(self) -> None:
        super().__init__()
        self.api_key = _env("COHERE_API_KEY")
        self.model = _env("COHERE_MODEL")
        self.embedding_model = _env("COHERE_EMBEDDING_MODEL", "embed-multilingual-v3.0")
        self.embedding_dimension = _env_int("COHERE_EMBEDDING_DIM", self.embedding_dimension)
        self.rerank_model = _env("COHERE_RERANK_MODEL")
        self.active = bool(self.api_key and self.model)
        if self.embedding_model.startswith("embed-english"):
            logger.error(
                "COHERE_EMBEDDING_MODEL=%s is English-only: Hebrew retrieval will be poor. "
                "Use a multilingual embedding model.",
                self.embedding_model,
            )

    def _headers(self) -> Dict[str, str]:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}

    async def _chat(self, prompt, *, system, temperature, max_tokens, json_mode: bool) -> str:
        self._require_active("COHERE_API_KEY / COHERE_MODEL")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.default_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.default_max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = await self._post(f"{self.BASE_URL}/chat", payload)
        tokens = ((data.get("usage") or {}).get("tokens")) or {}
        self.last_usage = {
            "input_tokens": int(tokens.get("input_tokens") or 0),
            "output_tokens": int(tokens.get("output_tokens") or 0),
        }
        content = ((data.get("message") or {}).get("content")) or []
        return "".join(c.get("text", "") for c in content if c.get("type") == "text").strip()

    async def generate_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> str:
        return await self._chat(prompt, system=system, temperature=temperature, max_tokens=max_tokens, json_mode=False)

    async def generate_json(self, prompt, *, system=None, temperature=0.0, max_tokens=None):
        text = await self._chat(
            prompt, system=(system or "") + JSON_SYSTEM_SUFFIX, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        return _strip_to_json(text)

    async def generate_embeddings(self, texts: List[str], input_type: str = "search_document") -> List[List[float]]:
        if not (self.api_key and self.embedding_model):
            raise AIConfigError("cohere: embeddings not configured")
        out: List[List[float]] = []
        for i in range(0, len(texts), 96):  # API batch limit
            batch = [t or " " for t in texts[i : i + 96]]
            payload: Dict[str, Any] = {
                "model": self.embedding_model,
                "texts": batch,
                "input_type": input_type if input_type in {"search_query", "search_document"} else "search_document",
                "embedding_types": ["float"],
            }
            if self.embedding_model.startswith("embed-v4"):
                payload["output_dimension"] = self.embedding_dimension
            data = await self._post(f"{self.BASE_URL}/embed", payload)
            vectors = ((data.get("embeddings") or {}).get("float")) or []
            if len(vectors) != len(batch):
                raise AIProviderError("cohere: embedding count mismatch")
            out.extend(self._check_vector(v) for v in vectors)
        return out

    async def rerank(self, query: str, documents: List[str], top_n: int) -> List[tuple[int, float]]:
        """Return [(document_index, relevance)] best first. Requires COHERE_RERANK_MODEL."""
        if not (self.api_key and self.rerank_model):
            raise AIConfigError("cohere: rerank model not configured")
        payload = {"model": self.rerank_model, "query": query, "documents": documents, "top_n": min(top_n, len(documents))}
        data = await self._post(f"{self.BASE_URL}/rerank", payload)
        return [(int(r["index"]), float(r.get("relevance_score", 0.0))) for r in data.get("results") or []]


# ── Ollama (local development) ────────────────────────────────────────────
class OllamaProvider(BaseAIProvider):
    name = "ollama"

    def __init__(self) -> None:
        super().__init__()
        self.base_url = _env("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/").removesuffix("/api")
        self.model = _env("OLLAMA_MODEL")
        self.embedding_model = _env("OLLAMA_EMBEDDING_MODEL") or self.model
        self.embedding_dimension = _env_int("OLLAMA_EMBEDDING_DIM", self.embedding_dimension)
        self.timeout_s = _env_float("OLLAMA_TIMEOUT_SECONDS", 120.0)
        self.active = bool(self.model)

    async def _chat(self, prompt, *, system, temperature, max_tokens, json_mode: bool) -> str:
        self._require_active("OLLAMA_MODEL")
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.default_temperature if temperature is None else temperature,
                "num_predict": max_tokens or self.default_max_tokens,
            },
        }
        if json_mode:
            payload["format"] = "json"
        data = await self._post(f"{self.base_url}/api/chat", payload)
        return ((data.get("message") or {}).get("content") or "").strip()

    async def generate_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> str:
        return await self._chat(prompt, system=system, temperature=temperature, max_tokens=max_tokens, json_mode=False)

    async def generate_json(self, prompt, *, system=None, temperature=0.0, max_tokens=None):
        text = await self._chat(
            prompt, system=(system or "") + JSON_SYSTEM_SUFFIX, temperature=temperature, max_tokens=max_tokens, json_mode=True
        )
        return _strip_to_json(text)

    async def generate_embeddings(self, texts: List[str], input_type: str = "search_document") -> List[List[float]]:
        if not self.embedding_model:
            raise AIConfigError("ollama: embedding model not configured")
        data = await self._post(f"{self.base_url}/api/embed", {"model": self.embedding_model, "input": texts, "truncate": True})
        vectors = data.get("embeddings") or []
        if len(vectors) != len(texts):
            raise AIProviderError("ollama: embedding count mismatch")
        return [self._check_vector(v) for v in vectors]


PROVIDERS = {
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
    "openrouter": OpenRouterProvider,
    "openai_compatible": OpenAICompatibleProvider,
    "anthropic": AnthropicProvider,
    "cohere": CohereProvider,
    "ollama": OllamaProvider,
}


def get_ai_provider(provider_name: Optional[str] = None) -> BaseAIProvider:
    """Factory — returns a (possibly inactive) provider instance."""
    name = (provider_name or _env("AI_PROVIDER", "gemini") or "gemini").strip().lower()
    cls = PROVIDERS.get(name)
    if cls is None:
        logger.error("Unknown AI provider '%s'; known: %s", name, ", ".join(sorted(PROVIDERS)))
        cls = GeminiProvider
    provider = cls()
    if not provider.active:
        logger.warning("AI provider '%s' is not configured (inactive).", name)
    return provider


# ── Streaming (Ask AI) ────────────────────────────────────────────────────
import json as _json  # noqa: E402
from typing import AsyncIterator  # noqa: E402


async def _stream_lines(provider: BaseAIProvider, url: str, payload: Dict[str, Any], headers: Dict[str, str]) -> AsyncIterator[str]:
    """POST and yield response lines; maps HTTP errors like ``_post`` (no mid-stream retry)."""
    try:
        async with provider._client().stream("POST", url, json=payload, headers=headers) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", "replace")[:300]
                if resp.status_code in (401, 403):
                    raise AIConfigError(f"{provider.name}: authentication failed ({resp.status_code})")
                if resp.status_code == 429:
                    raise AIRateLimited(f"{provider.name}: rate limited")
                if resp.status_code >= 500:
                    raise AITransientError(f"{provider.name}: server error {resp.status_code}")
                raise AIProviderError(f"{provider.name}: HTTP {resp.status_code}: {body}")
            async for line in resp.aiter_lines():
                yield line
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise AITransientError(f"{provider.name}: {type(exc).__name__}") from exc


def _sse_json(line: str) -> Optional[Dict[str, Any]]:
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if not data or data == "[DONE]":
        return None
    try:
        parsed = _json.loads(data)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


async def _base_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    """Default: providers without streaming yield the whole answer once."""
    yield await self.generate_text(prompt, system=system, temperature=temperature, max_tokens=max_tokens)


async def _openai_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    self._require_active(f"{self.env_prefix}_BASE_URL / _MODEL / _API_KEY")
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {
        "model": self.model,
        "messages": messages,
        "temperature": self.default_temperature if temperature is None else temperature,
        "max_tokens": max_tokens or self.default_max_tokens,
        "stream": True,
    }
    async for line in _stream_lines(self, f"{self.base_url}/chat/completions", payload, self._headers()):
        event = _sse_json(line)
        if not event:
            continue
        for choice in event.get("choices") or []:
            text = ((choice.get("delta") or {}).get("content")) or ""
            if text:
                yield text


async def _gemini_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    self._require_active("GEMINI_API_KEY / GEMINI_MODEL")
    payload: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": self.default_temperature if temperature is None else temperature,
            "maxOutputTokens": max_tokens or self.default_max_tokens,
        },
    }
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    url = f"{self.BASE_URL}/models/{self.model}:streamGenerateContent?alt=sse"
    async for line in _stream_lines(self, url, payload, self._headers()):
        event = _sse_json(line)
        if not event:
            continue
        for candidate in event.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                if part.get("text"):
                    yield part["text"]


async def _anthropic_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    self._require_active("ANTHROPIC_API_KEY / ANTHROPIC_MODEL")
    payload: Dict[str, Any] = {
        "model": self.model,
        "max_tokens": max_tokens or self.default_max_tokens,
        "temperature": self.default_temperature if temperature is None else temperature,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
    }
    if system:
        payload["system"] = system
    async for line in _stream_lines(self, f"{self.BASE_URL}/messages", payload, self._headers()):
        event = _sse_json(line)
        if event and event.get("type") == "content_block_delta":
            text = (event.get("delta") or {}).get("text") or ""
            if text:
                yield text
        elif event and event.get("type") == "error":
            raise AIProviderError(f"anthropic: {(event.get('error') or {}).get('type', 'stream error')}")


async def _cohere_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    self._require_active("COHERE_API_KEY / COHERE_MODEL")
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {
        "model": self.model,
        "messages": messages,
        "temperature": self.default_temperature if temperature is None else temperature,
        "max_tokens": max_tokens or self.default_max_tokens,
        "stream": True,
    }
    async for line in _stream_lines(self, f"{self.BASE_URL}/chat", payload, self._headers()):
        event = _sse_json(line)
        if event and event.get("type") == "content-delta":
            text = ((((event.get("delta") or {}).get("message") or {}).get("content")) or {}).get("text") or ""
            if text:
                yield text


async def _ollama_stream_text(self, prompt, *, system=None, temperature=None, max_tokens=None) -> AsyncIterator[str]:
    self._require_active("OLLAMA_MODEL")
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {"model": self.model, "messages": messages, "stream": True}
    async for line in _stream_lines(self, f"{self.base_url}/api/chat", payload, self._headers()):
        try:
            event = _json.loads(line) if line.strip() else None
        except ValueError:
            event = None
        if event:
            text = (event.get("message") or {}).get("content") or ""
            if text:
                yield text


BaseAIProvider.stream_text = _base_stream_text
OpenAICompatibleProvider.stream_text = _openai_stream_text
GeminiProvider.stream_text = _gemini_stream_text
AnthropicProvider.stream_text = _anthropic_stream_text
CohereProvider.stream_text = _cohere_stream_text
OllamaProvider.stream_text = _ollama_stream_text
