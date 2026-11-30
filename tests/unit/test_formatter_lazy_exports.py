# tests/unit/test_formatter_lazy_exports.py

"""F17 / C24: the formatter package must not drag the whole agent in on import."""

from __future__ import annotations

import subprocess
import sys

import pytest

import palatium_ai.application.agents.formatter as formatter_pkg

_AGENT_MODULE = "palatium_ai.application.agents.formatter.agent"


def _imported_modules(code: str) -> list[str]:
    result = subprocess.run(  # noqa: S603 - fixed code string, current interpreter
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.split()


def test_leaf_submodule_import_skips_the_agent_module() -> None:
    """Importing ``formatter.messages`` must not execute ``formatter.agent``."""
    code = (
        "import sys\n"
        "import palatium_ai.application.agents.formatter.messages  # noqa: F401\n"
        "print(' '.join(sorted(sys.modules)))\n"
    )
    loaded = _imported_modules(code)
    assert _AGENT_MODULE not in loaded


def test_public_exports_still_resolve_to_the_real_objects() -> None:
    """Lazy lookup returns the very objects the owning modules define."""
    from palatium_ai.application.agents.formatter.agent import FormatterAgent
    from palatium_ai.application.agents.formatter.cleanup import mechanical_cleanup
    from palatium_ai.application.agents.formatter.config import FORMATTER_CONFIG
    from palatium_ai.application.agents.formatter.parsing import parse_formatter_document

    assert formatter_pkg.FORMATTER_CONFIG is FORMATTER_CONFIG
    assert formatter_pkg.FormatterAgent is FormatterAgent
    assert formatter_pkg.mechanical_cleanup is mechanical_cleanup
    assert formatter_pkg.parse_formatter_document is parse_formatter_document


def test_unknown_attribute_still_raises_attribute_error() -> None:
    """Lazy lookup must not turn typos into silent ``None``."""
    with pytest.raises(AttributeError, match="not_a_formatter_export"):
        formatter_pkg.not_a_formatter_export  # type: ignore[attr-defined]  # noqa: B018


def test_dir_lists_the_public_exports() -> None:
    assert set(formatter_pkg.__all__) <= set(dir(formatter_pkg))
