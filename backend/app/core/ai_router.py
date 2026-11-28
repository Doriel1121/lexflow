import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from app.core.ai_provider import BaseAIProvider, get_ai_provider
from app.core.config import settings

logger = logging.getLogger(__name__)


class AITask(str, Enum):
    READER = "reader"
    DRAFTING = "drafting"
    EMBEDDING = "embedding"


class AIIntent(str, Enum):
    DOCUMENT_ANALYSIS = "document_analysis"
    DOCUMENT_QA = "document_qa"
    LEGAL_REASONING = "legal_reasoning"
    SUMMARIZATION = "summarization"
    CLASSIFICATION = "classification"
    DRAFTING = "drafting"
    EMBEDDING = "embedding"
    EVALUATION = "evaluation"
    GENERAL = "general"


class AIRiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class AITaskContext:
    """Policy inputs used to choose the best provider for an AI operation."""

    task: AITask | str
    feature: str = ""
    intent: AIIntent | str = AIIntent.GENERAL
    language: str = ""
    input_chars: int = 0
    risk_level: AIRiskLevel | str = AIRiskLevel.MEDIUM
    requires_citations: bool = False

    @property
    def task_name(self) -> str:
        return self.task.value if isinstance(self.task, AITask) else str(self.task)

    @property
    def intent_name(self) -> str:
        return self.intent.value if isinstance(self.intent, AIIntent) else str(self.intent)

    @property
    def risk_name(self) -> str:
        return self.risk_level.value if isinstance(self.risk_level, AIRiskLevel) else str(self.risk_level)

    @property
    def is_hebrew(self) -> bool:
        return self.language.lower().startswith("he")


class CircuitBreaker:
    """Per-process breaker: after N consecutive failures a provider is skipped for a
    cool-down period, so an outage costs one timeout per window instead of per call."""

    def __init__(self, failure_threshold: int = 5, cooldown_seconds: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def is_open(self, name: str) -> bool:
        return self._open_until.get(name, 0.0) > time.monotonic()

    def success(self, name: str) -> None:
        self._failures.pop(name, None)
        self._open_until.pop(name, None)

    def failure(self, name: str) -> None:
        count = self._failures.get(name, 0) + 1
        self._failures[name] = count
        if count >= self.failure_threshold:
            self._open_until[name] = time.monotonic() + self.cooldown_seconds
            self._failures[name] = 0
            logger.error("AI provider '%s' circuit opened for %ss", name, self.cooldown_seconds)


breaker = CircuitBreaker()


class ResilientProvider:
    """Tries the routed provider, then the fallback, on runtime failures (timeouts,
    5xx, 429, auth/config errors) — not only when a provider is unconfigured.

    Embeddings are never failed over: vectors from different models live in
    different spaces, and mixing them silently corrupts semantic search.
    """

    def __init__(self, chain: list, *, allow_fallback: bool = True) -> None:
        self._chain = [p for i, p in enumerate(chain) if p is not None and p not in chain[:i]]
        self._allow_fallback = allow_fallback
        self.served_by: Optional[str] = None

    # ── provider-like attributes (telemetry, callers) ─────────────────
    def _first_usable(self):
        for provider in self._chain:
            if getattr(provider, "active", False) and not breaker.is_open(getattr(provider, "name", "")):
                return provider
        for provider in self._chain:
            if getattr(provider, "active", False):
                return provider
        return self._chain[0] if self._chain else None

    @property
    def primary(self):
        return self._chain[0] if self._chain else None

    @property
    def active(self) -> bool:
        return any(getattr(p, "active", False) for p in self._chain)

    @property
    def name(self) -> str:
        provider = self._first_usable()
        return getattr(provider, "name", "unknown") if provider else "unknown"

    def __getattr__(self, item):
        # model, model_name, embedding_model, embedding_dimension, rerank, last_usage, ...
        provider = self._first_usable()
        if provider is None:
            raise AttributeError(item)
        return getattr(provider, item)

    async def _call(self, method: str, *args, **kwargs):
        from app.core.ai_provider import AIProviderError

        candidates = [p for p in self._chain if getattr(p, "active", False)]
        if not self._allow_fallback:
            candidates = candidates[:1]
        if not candidates:
            raise AIProviderError("No configured AI provider for this task")
        last_exc: Optional[BaseException] = None
        for provider in candidates:
            name = getattr(provider, "name", type(provider).__name__)
            if breaker.is_open(name) and provider is not candidates[-1]:
                continue
            try:
                result = await getattr(provider, method)(*args, **kwargs)
                breaker.success(name)
                self.served_by = name
                if provider is not candidates[0]:
                    logger.warning("AI call %s served by fallback provider '%s'", method, name)
                return result
            except (AIProviderError, asyncio.TimeoutError) as exc:
                breaker.failure(name)
                last_exc = exc
                logger.warning("AI provider '%s' failed on %s: %s", name, method, exc)
        raise last_exc  # type: ignore[misc]

    async def generate_text(self, prompt: str, **kwargs):
        return await self._call("generate_text", prompt, **kwargs)

    async def generate_json(self, prompt: str, **kwargs):
        return await self._call("generate_json", prompt, **kwargs)

    async def generate_embedding(self, text: str, **kwargs):
        return await self._call("generate_embedding", text, **kwargs)

    async def generate_embeddings(self, texts: list, **kwargs):
        return await self._call("generate_embeddings", texts, **kwargs)

    async def stream_text(self, prompt: str, **kwargs):
        """Stream from the first healthy provider. Falls back only if a provider fails
        before producing any output (a half-streamed answer is never mixed)."""
        from app.core.ai_provider import AIProviderError

        candidates = [p for p in self._chain if getattr(p, "active", False)]
        if not candidates:
            raise AIProviderError("No configured AI provider for this task")
        last_exc: Optional[BaseException] = None
        for provider in candidates:
            name = getattr(provider, "name", type(provider).__name__)
            if breaker.is_open(name) and provider is not candidates[-1]:
                continue
            started = False
            try:
                async for chunk in provider.stream_text(prompt, **kwargs):
                    started = True
                    yield chunk
                breaker.success(name)
                self.served_by = name
                return
            except (AIProviderError, asyncio.TimeoutError) as exc:
                breaker.failure(name)
                last_exc = exc
                if started:
                    raise
                logger.warning("AI provider '%s' failed to stream: %s", name, exc)
        raise last_exc  # type: ignore[misc]


class AIRouter:
    """Resolve the correct AI provider using task defaults plus policy context."""

    def __init__(self) -> None:
        self._provider_cache: dict[str, BaseAIProvider] = {}

    def provider_for(
        self,
        task: AITask | str,
        context: Optional[AITaskContext] = None,
    ) -> ResilientProvider:
        task_name = task.value if isinstance(task, AITask) else str(task)
        effective_context = context or AITaskContext(task=task_name)
        configured = self._policy_provider(task_name, effective_context)
        chain = [self._get_provider(configured)]

        fallback_name = (settings.AI_FALLBACK_PROVIDER or settings.AI_PROVIDER or "").strip().lower()
        is_embedding = task_name == AITask.EMBEDDING.value
        # Embeddings never get a fallback in the chain: vectors from another model live in a
        # different space. (Keeping it out also stops telemetry from reporting the fallback's
        # name, and stops an inactive primary from silently embedding with another model.)
        if fallback_name and fallback_name != configured.lower() and not is_embedding:
            chain.append(self._get_provider(fallback_name))

        logger.debug(
            "AI task '%s' intent='%s' feature='%s' routed to '%s' (fallback=%s).",
            task_name,
            effective_context.intent_name,
            effective_context.feature,
            configured,
            None if is_embedding else (fallback_name or None),
        )
        return ResilientProvider(chain, allow_fallback=not is_embedding)

    def clear_cache(self) -> None:
        """Clear cached provider instances, mainly useful for tests or env reloads."""
        self._provider_cache.clear()

    def _get_provider(self, provider_name: str) -> BaseAIProvider:
        normalized = (provider_name or settings.AI_PROVIDER or "gemini").strip().lower()
        if normalized not in self._provider_cache:
            self._provider_cache[normalized] = get_ai_provider(normalized)
        return self._provider_cache[normalized]

    def _policy_provider(self, task_name: str, context: AITaskContext) -> str:
        if task_name == AITask.EMBEDDING.value:
            return self._configured_provider(task_name)

        if task_name == AITask.DRAFTING.value:
            return self._first_configured(
                getattr(settings, "AI_LEGAL_DRAFTING_PROVIDER", ""),
                settings.AI_DRAFTING_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        if task_name == AITask.READER.value:
            return self._reader_policy_provider(context)

        return self._configured_provider(task_name)

    def _reader_policy_provider(self, context: AITaskContext) -> str:
        intent = context.intent_name.lower()
        risk = context.risk_name.lower()
        is_long_context = context.input_chars >= int(getattr(settings, "AI_LONG_DOCUMENT_THRESHOLD_CHARS", 25000) or 25000)

        if intent == AIIntent.LEGAL_REASONING.value or context.requires_citations or risk == AIRiskLevel.HIGH.value:
            return self._first_configured(
                getattr(settings, "AI_LEGAL_REASONING_PROVIDER", ""),
                settings.AI_READER_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        if intent == AIIntent.DOCUMENT_ANALYSIS.value and context.feature in {"document_intelligence", "document_processing"}:
            return self._first_configured(
                getattr(settings, "AI_DOCUMENT_ANALYSIS_PROVIDER", ""),
                getattr(settings, "AI_LONG_CONTEXT_PROVIDER", ""),
                settings.AI_READER_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        if is_long_context or intent in {AIIntent.DOCUMENT_ANALYSIS.value, AIIntent.DOCUMENT_QA.value}:
            return self._first_configured(
                getattr(settings, "AI_LONG_CONTEXT_PROVIDER", ""),
                settings.AI_READER_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        if intent == AIIntent.CLASSIFICATION.value:
            return self._first_configured(
                getattr(settings, "AI_CLASSIFICATION_PROVIDER", ""),
                settings.AI_READER_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        if intent == AIIntent.SUMMARIZATION.value and risk == AIRiskLevel.LOW.value:
            return self._first_configured(
                getattr(settings, "AI_LOW_RISK_PROVIDER", ""),
                settings.AI_READER_PROVIDER,
                settings.AI_PROVIDER,
                default="gemini",
            )

        return self._configured_provider(AITask.READER.value)

    def _configured_provider(self, task_name: str) -> str:
        task_provider = {
            AITask.READER.value: settings.AI_READER_PROVIDER,
            AITask.DRAFTING.value: settings.AI_DRAFTING_PROVIDER,
            AITask.EMBEDDING.value: settings.AI_EMBEDDING_PROVIDER,
        }.get(task_name, "")
        return self._first_configured(task_provider, settings.AI_PROVIDER, default="gemini")

    def _first_configured(self, *values: str, default: str) -> str:
        for value in values:
            if value and str(value).strip():
                return str(value).strip().lower()
        return default


ai_router = AIRouter()
