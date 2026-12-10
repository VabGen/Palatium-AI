# src/palatium_ai/domain/policies/__init__.py

"""Доменные политики и оси (055).

Eager-экспорты: пакет больше не ленивый. Причина прежнего ``__getattr__``
(``mcp.models → policies → continuity → agents → mcp.models``) устранена тем, что
оси и контракт классификатора живут в ``palatium_ai.domain.types`` (ADR 0020,
Slice 5). Импорт пакета теперь предсказуем: имя либо есть, либо это явная ошибка.
"""

from __future__ import annotations

from .address_preference import AddressPreferenceDecision, AddressPreferencePolicy
from .attachment_selection import AttachmentSelection, AttachmentSelectionPolicy
from .attachment_stickiness import (
    AttachmentRehydrateDecision,
    AttachmentStickinessDecision,
    AttachmentStickinessPolicy,
)
from .clarification import CLARIFY_MIN_CONFIDENCE, ClarificationGatePolicy
from .compact import CompactPolicy
from .contextualizer import ContextualizerGateDecision, ContextualizerPolicy
from .continuity import ContinuityPolicy, EffectiveRoutingIntent
from .critic import CriticGateDecision, CriticPolicy
from .dialog_correction import DialogCorrectionPolicy
from .extract_admission import ExtractAdmissionDecision, ExtractAdmissionPolicy
from .formatter_fast_path import (
    FormatterFastPathDecision,
    FormatterFastPathPolicy,
    FormatterPassthroughSignals,
)
from .formatter_memory_merge import FormatterMemoryMergeDecision, FormatterMemoryMergePolicy
from .fragment_dump import FragmentDumpPolicy, FragmentDumpRepair
from .grounded_answer import (
    GroundedAnswerDecision,
    GroundedAnswerPolicy,
    GroundedOutcome,
    GroundedShapeVerdict,
)
from .grounding import GroundingEmptyDecision, GroundingPolicy
from .hop_budget import HopBudgetDecision, HopBudgetPolicy
from .internal_vocabulary import InternalVocabularyPolicy
from .locale import ReplyLocalePolicy
from .mechanical_restructure import MechanicalRestructureDecision, MechanicalRestructurePolicy
from .memory_namespace import MemoryNamespaceBinding, MemoryNamespacePolicy
from .memory_recall import MemoryRecallDecision, MemoryRecallPolicy
from .meta_answer import MetaAnswerPolicy, MetaAnswerVerdict
from .motive_attribution import MotiveAttributionPolicy, MotiveEdit
from .origin_ceiling import INFERRED_SCORE_FACTOR, OriginCeilingPolicy
from .parallel_workers import ParallelWorkerPolicy, ParallelWorkersDecision
from .phatic import claims_prior_greeting, has_prior_greeting
from .presentation import PresentationOwnershipDecision, PresentationOwnershipPolicy
from .presentation_icons import PresentationIconPolicy
from .promotion import PromotionPolicy
from .prompt_assembly import AssembledPrompt, PromptAssemblyParts, PromptAssemblyPolicy
from .repeat import AnswerFingerprint, RepeatGuard, RepeatVerdict, answer_hash, fingerprint_answer
from .researcher_tier import ResearcherTierDecision, ResearcherTierPolicy
from .response_cache import ResponseCacheKeyParts, ResponseCacheKeyPolicy
from .retention import RetentionDecision, RetentionPolicy, RetentionWindows
from .retrieval import LAST_RESORT_PLATFORM_TOOLS, RetrievalBindingDecision, RetrievalPolicy
from .revision import RevisionPolicy
from .rewrite_coverage import RewriteCoverage, RewriteCoveragePolicy
from .rewrite_voice import RewriteVoicePolicy
from .scratchpad import SessionScratchpadPolicy
from .shape import ShapeRecipe, ShapeRecipePolicy, ShapeVerdict
from .slot_answer import SlotAnswer, SlotAnswerPolicy
from .transform import TransformPolicy, TransformRouteDecision
from .types import (
    GROUNDING_DEFAULT,
    LOW_RISK_ROUTE_STRATEGIES,
    RESPONSE_SHAPE_DEFAULT,
    SUBSTANTIVE_USER_PAYLOAD_CHARS,
    TRANSFORMATION_DEFAULT,
    AgentRole,
    ContinuationKind,
    ExecutionStrategy,
    GroundingMode,
    ModelTier,
    ResolvedUncertaintyDisposition,
    ResponseShape,
    RouteStrategy,
    TaskKind,
    TransformationKind,
    UncertaintyDisposition,
    UnderspecificationKind,
    UntrustedContentAction,
)
from .uncertainty import UncertaintyDecision, UncertaintyPolicy, UncertaintySignals
from .untrusted_content import (
    DEFAULT_UNTRUSTED_CONTENT_THRESHOLDS,
    FENCED_ATTACHMENT_UNTRUSTED_CONTENT_THRESHOLDS,
    UntrustedContentPolicy,
    UntrustedContentResult,
    UntrustedContentThresholds,
    budget_untrusted_text,
    count_fence_blocks,
)
from .verbosity import BUDGET_DEFAULT, VerbosityPolicy
from .vision import VisionBlockReason, VisionDecision, VisionPolicy, normalise_image_mime
from .worker_prose import WorkerProsePolicy
from .writer_tier import WriterTierDecision, WriterTierPolicy

__all__ = [
    "BUDGET_DEFAULT",
    "CLARIFY_MIN_CONFIDENCE",
    "DEFAULT_UNTRUSTED_CONTENT_THRESHOLDS",
    "FENCED_ATTACHMENT_UNTRUSTED_CONTENT_THRESHOLDS",
    "GROUNDING_DEFAULT",
    "INFERRED_SCORE_FACTOR",
    "LAST_RESORT_PLATFORM_TOOLS",
    "LOW_RISK_ROUTE_STRATEGIES",
    "RESPONSE_SHAPE_DEFAULT",
    "SUBSTANTIVE_USER_PAYLOAD_CHARS",
    "TRANSFORMATION_DEFAULT",
    "AddressPreferenceDecision",
    "AddressPreferencePolicy",
    "AgentRole",
    "AnswerFingerprint",
    "AssembledPrompt",
    "AttachmentRehydrateDecision",
    "AttachmentSelection",
    "AttachmentSelectionPolicy",
    "AttachmentStickinessDecision",
    "AttachmentStickinessPolicy",
    "ClarificationGatePolicy",
    "CompactPolicy",
    "ContextualizerGateDecision",
    "ContextualizerPolicy",
    "ContinuationKind",
    "ContinuityPolicy",
    "CriticGateDecision",
    "CriticPolicy",
    "DialogCorrectionPolicy",
    "EffectiveRoutingIntent",
    "ExecutionStrategy",
    "ExtractAdmissionDecision",
    "ExtractAdmissionPolicy",
    "FormatterFastPathDecision",
    "FormatterFastPathPolicy",
    "FormatterMemoryMergeDecision",
    "FormatterMemoryMergePolicy",
    "FormatterPassthroughSignals",
    "FragmentDumpPolicy",
    "FragmentDumpRepair",
    "GroundedAnswerDecision",
    "GroundedAnswerPolicy",
    "GroundedOutcome",
    "GroundedShapeVerdict",
    "GroundingEmptyDecision",
    "GroundingMode",
    "GroundingPolicy",
    "HopBudgetDecision",
    "HopBudgetPolicy",
    "InternalVocabularyPolicy",
    "MechanicalRestructureDecision",
    "MechanicalRestructurePolicy",
    "MemoryNamespaceBinding",
    "MemoryNamespacePolicy",
    "MemoryRecallDecision",
    "MemoryRecallPolicy",
    "MetaAnswerPolicy",
    "MetaAnswerVerdict",
    "ModelTier",
    "MotiveAttributionPolicy",
    "MotiveEdit",
    "OriginCeilingPolicy",
    "ParallelWorkerPolicy",
    "ParallelWorkersDecision",
    "PresentationIconPolicy",
    "PresentationOwnershipDecision",
    "PresentationOwnershipPolicy",
    "PromotionPolicy",
    "PromptAssemblyParts",
    "PromptAssemblyPolicy",
    "RepeatGuard",
    "RepeatVerdict",
    "ReplyLocalePolicy",
    "ResearcherTierDecision",
    "ResearcherTierPolicy",
    "ResolvedUncertaintyDisposition",
    "ResponseCacheKeyParts",
    "ResponseCacheKeyPolicy",
    "ResponseShape",
    "RetentionDecision",
    "RetentionPolicy",
    "RetentionWindows",
    "RetrievalBindingDecision",
    "RetrievalPolicy",
    "RevisionPolicy",
    "RewriteCoverage",
    "RewriteCoveragePolicy",
    "RewriteVoicePolicy",
    "RouteStrategy",
    "SessionScratchpadPolicy",
    "ShapeRecipe",
    "ShapeRecipePolicy",
    "ShapeVerdict",
    "SlotAnswer",
    "SlotAnswerPolicy",
    "TaskKind",
    "TransformPolicy",
    "TransformRouteDecision",
    "TransformationKind",
    "UncertaintyDecision",
    "UncertaintyDisposition",
    "UncertaintyPolicy",
    "UncertaintySignals",
    "UnderspecificationKind",
    "UntrustedContentAction",
    "UntrustedContentPolicy",
    "UntrustedContentResult",
    "UntrustedContentThresholds",
    "VerbosityPolicy",
    "VisionBlockReason",
    "VisionDecision",
    "VisionPolicy",
    "WorkerProsePolicy",
    "WriterTierDecision",
    "WriterTierPolicy",
    "answer_hash",
    "budget_untrusted_text",
    "claims_prior_greeting",
    "count_fence_blocks",
    "fingerprint_answer",
    "has_prior_greeting",
    "normalise_image_mime",
]
