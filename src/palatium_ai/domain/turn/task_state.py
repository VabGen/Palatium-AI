# src/palatium_ai/domain/turn/task_state.py

"""Session-scoped task state: ``user_goal`` / subgoals / covered sources (Agent-N P3).

Lives next to ``TurnState`` in ``sessions.context``, not inside a single-turn
LangGraph checkpoint. Survives dialog summarization because the session row is
the durable carrier (same pattern as ``turn_state`` / ``compact_preserve:goal``).

Update rule: replace the goal only on a new *explicit* ask. Short continue /
clarify shells («продолжай», «имею в виду …») merge into the open goal.
"""

from __future__ import annotations

import re

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SubgoalStatus = Literal["pending", "done", "skipped", "missing"]

#: Session.context key — sibling of ``turn_state``, not a second TurnState.
TASK_STATE_CONTEXT_KEY = "task_state"

#: Contract ceiling for the stored goal — declared once, used by the field and the policy.
#: A long paste (the ask endpoint accepts 32k chars) is clamped, not allowed to fail
#: pydantic validation out of graph preparation (2026-12-07: 5k-char ask → HTTP 500).
USER_GOAL_MAX_CHARS: int = 2_000

#: Lexemes that mean «keep going on the open goal», not a new ask.
_CONTINUE_SHELL: frozenset[str] = frozenset(
    {
        "продолжай",
        "продолжи",
        "продолжить",
        "продолжение",
        "дальше",
        "далее",
        "ещё",
        "еще",
        "continue",
        "go on",
        "keep going",
        "keep on",
    }
)

#: Short residual asks that refine the open goal (N7 clarifications).
_CLARIFY_PREFIXES: tuple[str, ...] = (
    "имею в виду",
    "я имею в виду",
    "и ",
    "а ",
    "ещё ",
    "еще ",
    "также ",
    "плюс ",
)

_WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё]{3,}", re.UNICODE)

#: Stopwords stripped when minting key_terms (ru/en, closed list — structural only).
_STOP: frozenset[str] = frozenset(
    {
        "какие",
        "какой",
        "какая",
        "какое",
        "пожалуйста",
        "нужно",
        "надо",
        "скажи",
        "расскажи",
        "покажи",
        "открой",
        "найди",
        "there",
        "what",
        "which",
        "please",
        "show",
        "open",
        "find",
        "the",
        "and",
        "для",
        "или",
        "это",
        "как",
        "что",
        "про",
    }
)

#: Default checklist stems when the goal is about contract requisites.
_REQUISITE_SUBGOALS: tuple[tuple[str, str], ...] = (
    ("parties", "стороны / контрагенты"),
    ("number_date", "номер и дата"),
    ("subject", "предмет"),
    ("price_terms", "цена и срок оплаты"),
    ("bank", "банковские реквизиты"),
)


class Subgoal(BaseModel):
    """One checklist item under the open ``user_goal``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=500)
    status: SubgoalStatus = "pending"


class TaskState(BaseModel):
    """Open task for a thread: original ask + checklist + coverage cursor."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str = Field(min_length=1, max_length=128)
    version: int = Field(default=0, ge=0)
    #: Original explicit formulation (not a continue shell).
    user_goal: str = Field(default="", max_length=USER_GOAL_MAX_CHARS)
    key_terms: tuple[str, ...] = ()
    subgoals: tuple[Subgoal, ...] = ()
    pending_question: str | None = Field(default=None, max_length=1_000)
    #: Source ids / section labels already consumed (document_id, attachment slice, …).
    covered_sources: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _unique(self) -> TaskState:
        ids = [item.id for item in self.subgoals]
        if len(set(ids)) != len(ids):
            raise ValueError("subgoals содержит дубликаты id")
        if len(set(self.covered_sources)) != len(self.covered_sources):
            raise ValueError("covered_sources содержит дубликаты")
        if len(set(self.key_terms)) != len(self.key_terms):
            raise ValueError("key_terms содержит дубликаты")
        return self

    @property
    def is_open(self) -> bool:
        return bool(self.user_goal.strip())

    def pending_subgoals(self) -> tuple[Subgoal, ...]:
        return tuple(item for item in self.subgoals if item.status == "pending")

    def with_covered(self, *source_ids: str) -> TaskState:
        seen = set(self.covered_sources)
        added = [sid for sid in source_ids if sid and sid not in seen]
        if not added:
            return self
        return self.model_copy(update={"covered_sources": (*self.covered_sources, *added)})

    def with_subgoal_status(self, subgoal_id: str, status: SubgoalStatus) -> TaskState:
        updated = tuple(item if item.id != subgoal_id else item.model_copy(update={"status": status}) for item in self.subgoals)
        return self.model_copy(update={"subgoals": updated})

    def with_pending_question(self, question: str | None) -> TaskState:
        text = (question or "").strip() or None
        return self.model_copy(update={"pending_question": text})


class TaskStatePolicy:
    """Pure rules for when / how the open goal updates (no I/O)."""

    #: Soft ceiling: asks shorter than this are shells / clarifications, not new goals.
    SUBSTANTIVE_CHARS: int = 24

    @classmethod
    def is_continue_shell(cls, user_text: str | None) -> bool:
        raw = " ".join((user_text or "").casefold().split())
        if not raw:
            return False
        if raw in _CONTINUE_SHELL:
            return True
        # «а что по остальному» / «что ещё» — residual continue over open goal.
        if "остальн" in raw or raw in {"что ещё", "что еще", "а ещё", "а еще"}:
            return True
        tokens = [token.strip(".,;:!?…") for token in raw.split() if token.strip(".,;:!?…")]
        if not tokens or len(tokens) > 5:
            return False
        fillers = {"пожалуйста", "please", "ну", "да", "ok", "ок", "а", "и"}
        core = [token for token in tokens if token not in fillers]
        return len(core) == 1 and core[0] in _CONTINUE_SHELL

    @classmethod
    def is_short_clarification(cls, user_text: str | None) -> bool:
        """True when the ask refines the open goal without replacing it (N7)."""
        text = " ".join((user_text or "").strip().split())
        if not text or cls.is_continue_shell(text):
            return False
        if len(text) >= cls.SUBSTANTIVE_CHARS and not any(text.casefold().startswith(prefix) for prefix in _CLARIFY_PREFIXES):
            return False
        folded = text.casefold()
        return any(folded.startswith(prefix) for prefix in _CLARIFY_PREFIXES) or len(text) < cls.SUBSTANTIVE_CHARS

    @classmethod
    def should_replace_goal(cls, user_text: str | None, *, has_open_goal: bool) -> bool:
        """Replace only on a new explicit ask — never on continue / short clarify shells."""
        text = (user_text or "").strip()
        if not text:
            return False
        if cls.is_continue_shell(text):
            return False
        if has_open_goal and cls.is_short_clarification(text):
            return False
        return len(text) >= cls.SUBSTANTIVE_CHARS or not has_open_goal

    @classmethod
    def extract_key_terms(cls, text: str, *, limit: int = 8) -> tuple[str, ...]:
        terms: list[str] = []
        seen: set[str] = set()
        for match in _WORD_RE.finditer(text or ""):
            token = match.group(0).casefold()
            if token in _STOP or token in seen:
                continue
            seen.add(token)
            terms.append(token)
            if len(terms) >= limit:
                break
        return tuple(terms)

    @classmethod
    def default_subgoals(cls, goal: str) -> tuple[Subgoal, ...]:
        folded = (goal or "").casefold()
        if "реквизит" in folded or "договор" in folded:
            return tuple(Subgoal(id=sid, text=label) for sid, label in _REQUISITE_SUBGOALS)
        return ()

    @classmethod
    def clamp_goal(cls, text: str, *, limit: int = USER_GOAL_MAX_CHARS) -> str:
        """Fit a normalised ask into the ``user_goal`` contract, cutting on a word boundary.

        The goal is a compact session formulation, and the field owns the ceiling
        (``USER_GOAL_MAX_CHARS``); a policy that writes an over-long string makes
        ``TaskState`` raise from inside graph preparation, which kills the whole turn.
        Truncation happens once here, at word granularity, so the stored goal stays
        a readable prefix of the ask instead of a mid-word fragment.
        """
        if len(text) <= limit:
            return text
        head = text[:limit]
        cut = head.rfind(" ")
        clipped = (head[:cut] if cut > 0 else head).rstrip()
        return clipped or head

    @classmethod
    def mint(cls, *, thread_id: str, user_text: str, version: int = 0) -> TaskState:
        ask = " ".join(user_text.split())
        goal = cls.clamp_goal(ask)
        return TaskState(
            thread_id=thread_id,
            version=version,
            user_goal=goal,
            key_terms=cls.extract_key_terms(goal),
            # Detect the task kind on the full ask: the marker can sit past the clamp.
            subgoals=cls.default_subgoals(ask),
        )

    @classmethod
    def apply_user_turn(cls, state: TaskState | None, *, thread_id: str, user_text: str) -> TaskState:
        """Update (or mint) task state for this user turn."""
        text = " ".join((user_text or "").split())
        current = state if state is not None and state.thread_id == thread_id else None
        empty = TaskState(thread_id=thread_id) if current is None else current
        if current is None or not current.is_open:
            # Continue / empty shells never mint a goal — otherwise «продолжай» becomes the goal.
            if not text or cls.is_continue_shell(text) or cls.is_short_clarification(text):
                return empty
            return cls.mint(thread_id=thread_id, user_text=text, version=empty.version)
        if cls.is_continue_shell(text):
            return current
        if cls.is_short_clarification(text):
            if cls._is_self_identity_ask(text):
                # Seam 3b (owner step 4): a short self-identity ask («мои роли», «мой
                # отдел») is a self-contained question about the asker, not a refine of
                # the open document goal. Merged as a clarification it left the goal on
                # «посмотри документы», the goal-topic verifier read the correct roles
                # answer as a drift, and the revision hint rewrote it into the prior
                # document analysis (live P8 d13_roles/thread_files, 5/5).
                return cls.mint(thread_id=thread_id, user_text=text, version=current.version)
            return cls._merge_clarification(current, text)
        if cls.should_replace_goal(text, has_open_goal=True):
            return cls.mint(thread_id=thread_id, user_text=text, version=current.version)
        return current

    @staticmethod
    def _is_self_identity_ask(text: str) -> bool:
        """Ask is about the authenticated employee (roles / department / contacts / «кто я»)."""
        from palatium_ai.domain.mcp.edms_lexicon import text_signals_edms_self_identity

        return text_signals_edms_self_identity(text)

    @classmethod
    def _merge_clarification(cls, state: TaskState, text: str) -> TaskState:
        """Append a pending subgoal from a short refine («банковские», «срок оплаты»)."""
        label = text[:200]
        sid = f"clarify-{len(state.subgoals) + 1}"
        # Avoid duplicate labels.
        if any(item.text.casefold() == label.casefold() for item in state.subgoals):
            return state
        extra_terms = cls.extract_key_terms(text, limit=4)
        merged_terms = tuple(dict.fromkeys((*state.key_terms, *extra_terms)))
        return state.model_copy(
            update={
                "subgoals": (*state.subgoals, Subgoal(id=sid, text=label, status="pending")),
                "key_terms": merged_terms,
            }
        )

    @classmethod
    def continue_effective_text(cls, state: TaskState | None, *, raw_ask: str) -> str | None:
        """Rewrite a continue shell into «goal + pending checklist» for workers.

        Returns ``None`` when there is no open goal (caller keeps prior remount path).
        """
        if state is None or not state.is_open:
            return None
        if not cls.is_continue_shell(raw_ask) and not cls.is_short_clarification(raw_ask):
            return None
        pending = state.pending_subgoals()
        pending_bits = ", ".join(item.text for item in pending[:5]) if pending else ""
        covered = ", ".join(state.covered_sources[-4:]) if state.covered_sources else ""
        parts = [state.user_goal.strip()]
        if pending_bits:
            parts.append(f"незакрытые пункты: {pending_bits}")
        if covered:
            parts.append(f"уже покрыто: {covered}")
        ask = (raw_ask or "").strip()
        if ask and not cls.is_continue_shell(ask):
            parts.append(ask)
        else:
            parts.append(
                "продолжай с места остановки по этой цели; "
                "не уходи в побочные разделы (форс-мажор и т.п.), если они не закрывают цель"
            )
        return "\n".join(parts)

    @classmethod
    def answer_holds_goal(cls, answer: str | None, state: TaskState | None, *, min_hits: int = 2) -> bool:
        """Lexical gate: answer must hit enough ``key_terms`` of the open goal."""
        if state is None or not state.is_open:
            return True
        terms = state.key_terms
        if not terms:
            return True
        folded = " ".join((answer or "").casefold().split())
        if not folded.strip():
            return False

        def _hit(term: str) -> bool:
            if term in folded:
                return True
            # Inflection: stem ≥4 chars matches either direction («реквизит»↔«реквизиты»).
            stem = term[: max(4, len(term) - 2)] if len(term) >= 5 else term
            return stem in folded

        hits = sum(1 for term in terms if _hit(term))
        return hits >= min(min_hits, len(terms))

    @classmethod
    def topic_revision_hint(cls, state: TaskState | None) -> str:
        """Internal revision feedback (not a user-facing template)."""
        goal = (state.user_goal if state is not None else "") or ""
        terms = ", ".join((state.key_terms if state is not None else ())[:6])
        return (
            "ответ не по вопросу: вернись к цели пользователя "
            f"«{goal[:200]}» (ключевые термины: {terms}). Не уходи в побочный раздел."
        )[:4_000]


__all__ = [
    "TASK_STATE_CONTEXT_KEY",
    "USER_GOAL_MAX_CHARS",
    "Subgoal",
    "SubgoalStatus",
    "TaskState",
    "TaskStatePolicy",
]
