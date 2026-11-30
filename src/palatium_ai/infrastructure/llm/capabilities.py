# src/palatium_ai/infrastructure/llm/capabilities.py

"""Факты о возможностях модели и согласование осей запроса (SPEC-006 §5).

Зачем этот модуль. `llm.reasoning_effort.dropped ×107` — это не «шум в логах», а признак
того, что решение «поддерживает ли модель ось» принималось в четырёх местах и нигде не было
записано как факт. Здесь оно записано один раз: `ModelCaps` — неизменяемые факты о модели,
`negotiate` — чистая функция «что из запрошенного модель примет».

Чего здесь **нет** и почему:

* нет таблицы «какую effort ставить по умолчанию» — это `ReasoningEffortPolicy` и
  `VerbosityPolicy` (050: второе мнение о том же решении);
* нет собственных чисел контекста и вывода — контекст берётся у
  `core/types/model_registry.context_limit_tokens` («единственный источник», 065), потолок
  вывода — у `core/finops/pricing.get_tier_model_specs` по уже разрешённому алиасу модели;
* нет догадки о `supports_json_schema`: список провайдеров, про которых **измерено**, что они
  отвергают `json_schema`, пуст, поэтому по умолчанию ось считается поддержанной, а
  фактическим источником истины остаётся обработка явного отказа провайдера в адаптере
  (`is_structured_output_unsupported`). Заполнять его «на глаз» запрещено.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Final, get_args

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.core.finops.pricing import get_tier_model_specs
from palatium_ai.core.types.model_registry import AbstractModelTier, abstract_tier_for, context_limit_tokens
from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity

#: Провайдеры, где LiteLLM действительно прокидывает ``reasoning_effort`` (OpenAI-совместимый
#: шлюз ≠ поддерживающий). Список — измеренный факт, а не пожелание: новый провайдер попадает
#: сюда только после проверки, что параметр не отвергнут.
_REASONING_EFFORT_PROVIDERS: Final[frozenset[str]] = frozenset({"anthropic"})
#: Провайдеры, принимающие OpenAI ``text.verbosity`` через LiteLLM.
_VERBOSITY_PROVIDERS: Final[frozenset[str]] = frozenset({"openai", "azure", "azure_ai"})
#: Провайдеры, про которых измерено, что они отвергают ``response_format=json_schema``.
#: Пусто сегодня: пред-полётный отказ не вводится на догадке (см. модульный докстринг).
_JSON_SCHEMA_UNSUPPORTED: Final[frozenset[str]] = frozenset()

_KNOWN_EFFORTS: Final[frozenset[str]] = frozenset(get_args(ReasoningEffort))
_KNOWN_VERBOSITIES: Final[frozenset[str]] = frozenset(get_args(TextVerbosity))

#: Имена осей в отчёте о согласовании. Стабильны: на них ссылаются Gherkin SPEC-006 §7 и
#: алерты по дропам, поэтому это не «текст для человека».
AXIS_REASONING_EFFORT: Final[str] = "reasoning_effort"
AXIS_VERBOSITY: Final[str] = "verbosity"
AXIS_RESPONSE_FORMAT: Final[str] = "response_format"
AXIS_ORDER: Final[tuple[str, ...]] = (AXIS_REASONING_EFFORT, AXIS_VERBOSITY, AXIS_RESPONSE_FORMAT)


class ModelCaps(BaseModel):
    """Что модель умеет. Неизменяемый факт; поведение — в политиках."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tier: AbstractModelTier
    #: То, что реально уходит провайдеру (``openai/tier-mid``), а не алиас агента.
    resolved_model: str = Field(min_length=1, max_length=200)
    supports_reasoning_effort: bool
    supports_verbosity: bool
    supports_json_schema: bool
    context_limit_tokens: int = Field(ge=0)
    #: 0 — «неизвестно»: потолок берётся из реестра цен только для известных алиасов, и
    #: выдумывать число для неизвестной модели запрещено.
    max_output_tokens: int = Field(ge=0)


class LLMParams(BaseModel):
    """Запрошенные оси одного вызова. ``None`` = ось не запрашивалась."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reasoning_effort: str | None = None
    verbosity: str | None = None
    #: Запрошен ли структурированный вывод через ``json_schema`` (не json_object).
    response_format_json_schema: bool = False


def provider_supports_reasoning_effort(provider: str) -> bool:
    """True when the provider is measured to accept ``reasoning_effort``."""
    return (provider or "").strip().lower() in _REASONING_EFFORT_PROVIDERS


def provider_supports_verbosity(provider: str) -> bool:
    """True when the provider is measured to accept ``text.verbosity``."""
    return (provider or "").strip().lower() in _VERBOSITY_PROVIDERS


def provider_supports_json_schema(provider: str) -> bool:
    """True unless the provider is measured to reject ``json_schema`` (see module doc)."""
    return (provider or "").strip().lower() not in _JSON_SCHEMA_UNSUPPORTED


@lru_cache(maxsize=64)
def _max_output_tokens(resolved_model: str) -> int:
    """Output ceiling for a resolved alias; ``0`` when the registry does not know it."""
    spec = get_tier_model_specs().get((resolved_model or "").strip())
    if not spec:
        return 0
    value = spec.get("max_output_tokens")
    return value if isinstance(value, int) and value >= 0 else 0


def caps_for_provider(
    provider: str,
    resolved_model: str,
    *,
    model_tier: str = "standard",
) -> ModelCaps:
    """Собрать факты о модели из уже разрешённых provider/model (без I/O).

    ``model_tier`` — runtime-тир ``AgentConfig`` (``nano|small|…``) или абстрактный: контекст
    считает ``model_registry``, поэтому здесь нет второй таблицы лимитов.
    """
    return ModelCaps(
        tier=abstract_tier_for(model_tier),
        resolved_model=resolved_model,
        supports_reasoning_effort=provider_supports_reasoning_effort(provider),
        supports_verbosity=provider_supports_verbosity(provider),
        supports_json_schema=provider_supports_json_schema(provider),
        context_limit_tokens=context_limit_tokens(model_tier=model_tier),
        max_output_tokens=_max_output_tokens(resolved_model),
    )


def negotiate(caps: ModelCaps, requested: LLMParams) -> tuple[LLMParams, tuple[str, ...]]:
    """Вернуть применённые оси и имена отброшенных (Gherkin SPEC-006 §7).

    Решение «поддерживается ли ось» — только по фактам ``caps``; значения осей не
    переинтерпретируются (это дело ``ReasoningEffortPolicy``/``VerbosityPolicy``).
    Неизвестное значение оси считается неподдержанным: провайдер отверг бы его целиком,
    а не «примерно понял».
    """
    dropped: list[str] = []

    effort = requested.reasoning_effort
    if effort is not None and (not caps.supports_reasoning_effort or effort not in _KNOWN_EFFORTS):
        dropped.append(AXIS_REASONING_EFFORT)
        effort = None

    verbosity = requested.verbosity
    if verbosity is not None and (not caps.supports_verbosity or verbosity not in _KNOWN_VERBOSITIES):
        dropped.append(AXIS_VERBOSITY)
        verbosity = None

    json_schema = requested.response_format_json_schema
    if json_schema and not caps.supports_json_schema:
        dropped.append(AXIS_RESPONSE_FORMAT)
        json_schema = False

    applied = LLMParams(
        reasoning_effort=effort,
        verbosity=verbosity,
        response_format_json_schema=json_schema,
    )
    # Порядок осей фиксирован: одинаковый набор дропов должен давать одинаковый ключ
    # дедупликации, иначе «107 одинаковых записей» превратятся в перемешанные.
    order = {name: index for index, name in enumerate(AXIS_ORDER)}
    return applied, tuple(sorted(dropped, key=order.__getitem__))


__all__ = [
    "AXIS_ORDER",
    "AXIS_REASONING_EFFORT",
    "AXIS_RESPONSE_FORMAT",
    "AXIS_VERBOSITY",
    "LLMParams",
    "ModelCaps",
    "caps_for_provider",
    "negotiate",
    "provider_supports_json_schema",
    "provider_supports_reasoning_effort",
    "provider_supports_verbosity",
]
