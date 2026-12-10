# mcp_servers/edms/edms_adapter/client/errors.py

"""Machine-readable EDMS client errors with repair hints."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class EdmsClientError(Exception):
    """Structured SED client failure (not a bare HTTPException)."""

    code: str
    message: str
    hint: str = ""
    allowed: tuple[str, ...] = field(default_factory=tuple)
    status_code: int | None = None

    def __str__(self) -> str:
        """Human-readable error with optional hint and allowed values."""
        parts = [f"{self.code}: {self.message}"]
        if self.hint:
            parts.append(f"hint={self.hint}")
        if self.allowed:
            parts.append(f"allowed={list(self.allowed)}")
        return "; ".join(parts)

    def as_dict(self) -> dict[str, object]:
        """JSON-serializable error payload for tool results.

        ``error`` is the boolean "this is a failure" marker, ``code`` carries the
        machine reason (``sed_*``). The Host's ``typed_tool_error`` reads the pair
        (see ``domain/mcp/tool_errors.py``) so the English ``message``/``hint`` never
        reach the model as tool output.
        """
        payload: dict[str, object] = {
            "error": True,
            "code": self.code,
            "message": self.message,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.allowed:
            payload["allowed"] = list(self.allowed)
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        return payload
