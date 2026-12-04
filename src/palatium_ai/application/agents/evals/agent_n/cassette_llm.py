# src/palatium_ai/application/agents/evals/agent_n/cassette_llm.py

"""Record/replay LLM wrapper for Agent-N live harness (CI-safe cassettes).

Cassette JSONL stores completions only — no prompts, no API keys. Replay is keyed
by call sequence within one case run (same graph → same call order).
"""

from __future__ import annotations

import json
import re

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from palatium_ai.domain.llm.models import LLMCompletion, LLMStreamDelta, LLMUsage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from pydantic import BaseModel

    from palatium_ai.domain.llm.controls import ReasoningEffort, TextVerbosity
    from palatium_ai.domain.llm.models import ChatMessage, LLMResponseFormat
    from palatium_ai.domain.ports.llm import LLMPort

CassetteMode = Literal["live", "record", "replay"]

#: Scrub accidental key-shaped tokens from recorded content (never log secrets).
_SECRET_PATTERN = re.compile(r"(?i)\b(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9_\-\.]+)\b")


def scrub_secrets(text: str) -> str:
    return _SECRET_PATTERN.sub("[REDACTED]", text)


@dataclass(slots=True)
class CassetteStore:
    """Ordered JSONL cassette for one (case_id, run_index)."""

    path: Path
    mode: CassetteMode
    _entries: list[dict[str, object]] = field(default_factory=list)
    _cursor: int = 0

    @classmethod
    def open(cls, path: Path, *, mode: CassetteMode) -> CassetteStore:
        store = cls(path=path, mode=mode)
        if mode == "replay":
            if not path.is_file():
                msg = f"cassette missing for replay: {path}"
                raise FileNotFoundError(msg)
            lines = path.read_text(encoding="utf-8").splitlines()
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                raw = json.loads(line)
                if not isinstance(raw, dict):
                    msg = f"cassette line must be object: {path}"
                    raise ValueError(msg)
                store._entries.append(raw)
        elif mode == "record":
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                path.unlink()
        return store

    def next_completion(self, *, role: str, model: str) -> LLMCompletion:
        if self._cursor >= len(self._entries):
            msg = f"cassette exhausted at seq={self._cursor} role={role} path={self.path}"
            raise LookupError(msg)
        entry = self._entries[self._cursor]
        self._cursor += 1
        response = entry.get("response")
        if not isinstance(response, dict):
            msg = f"cassette entry {self._cursor - 1} missing response object"
            raise ValueError(msg)
        usage_obj = response.get("usage")
        usage_raw: dict[str, Any] = usage_obj if isinstance(usage_obj, dict) else {}
        usage = LLMUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
            completion_tokens=int(usage_raw.get("completion_tokens") or 0),
            total_tokens=int(usage_raw.get("total_tokens") or 0),
            cache_read_tokens=int(usage_raw.get("cache_read_tokens") or 0),
            cache_write_tokens=int(usage_raw.get("cache_write_tokens") or 0),
        )
        content = scrub_secrets(str(response.get("content") or ""))
        return LLMCompletion(
            content=content,
            model=str(response.get("model") or model or "cassette"),
            usage=usage,
            finish_reason=(str(response["finish_reason"]) if response.get("finish_reason") else None),
            cost_usd=None,
        )

    def append_completion(self, *, role: str, model: str, completion: LLMCompletion) -> None:
        entry = {
            "seq": len(self._entries),
            "role": role,
            "model": model,
            "response": {
                "content": scrub_secrets(completion.content),
                "model": completion.model,
                "finish_reason": completion.finish_reason,
                "usage": {
                    "prompt_tokens": completion.usage.prompt_tokens,
                    "completion_tokens": completion.usage.completion_tokens,
                    "total_tokens": completion.usage.total_tokens,
                    "cache_read_tokens": completion.usage.cache_read_tokens,
                    "cache_write_tokens": completion.usage.cache_write_tokens,
                },
            },
        }
        self._entries.append(entry)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


class CassetteLLMPort:
    """``LLMPort`` proxy: live passthrough, or record/replay via :class:`CassetteStore`."""

    def __init__(self, inner: LLMPort, store: CassetteStore, *, role: str) -> None:
        self._inner = inner
        self._store = store
        self._role = role

    @property
    def resolved_model(self) -> str:
        return self._inner.resolved_model

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> LLMCompletion:
        if self._store.mode == "replay":
            return self._store.next_completion(role=self._role, model=model or self.resolved_model)
        completion = await self._inner.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        )
        if self._store.mode == "record":
            self._store.append_completion(
                role=self._role,
                model=model or completion.model or self.resolved_model,
                completion=completion,
            )
        return completion

    async def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        verbosity: TextVerbosity | None = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        if self._store.mode == "replay":
            completion = self._store.next_completion(role=self._role, model=model or self.resolved_model)
            if completion.content:
                yield LLMStreamDelta(content=completion.content)
            yield LLMStreamDelta(
                content="",
                finish_reason=completion.finish_reason or "stop",
                usage=completion.usage,
                model=completion.model,
            )
            return
        chunks: list[str] = []
        finish: str | None = None
        usage: LLMUsage | None = None
        cost_usd: float | None = None
        resolved_model = model or self.resolved_model
        async for delta in self._inner.generate_stream(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            response_model=response_model,
            response_schema=response_schema,
            timeout_seconds=timeout_seconds,
            reasoning_effort=reasoning_effort,
            verbosity=verbosity,
        ):
            if delta.content:
                chunks.append(delta.content)
            if delta.finish_reason:
                finish = delta.finish_reason
            if delta.usage is not None:
                usage = delta.usage
            if delta.cost_usd is not None:
                cost_usd = delta.cost_usd
            if delta.model:
                resolved_model = delta.model
            yield delta
        if self._store.mode == "record":
            self._store.append_completion(
                role=self._role,
                model=resolved_model,
                completion=LLMCompletion(
                    content="".join(chunks),
                    model=resolved_model,
                    usage=usage or LLMUsage(),
                    finish_reason=finish,
                    cost_usd=cost_usd,
                ),
            )


def cassette_path_for(root: Path, *, case_id: str, run_index: int) -> Path:
    return root / case_id / f"run_{run_index}.jsonl"


__all__ = [
    "CassetteLLMPort",
    "CassetteMode",
    "CassetteStore",
    "cassette_path_for",
    "scrub_secrets",
]
