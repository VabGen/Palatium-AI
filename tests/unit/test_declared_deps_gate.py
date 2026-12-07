# tests/unit/test_declared_deps_gate.py

"""The dependency-closure gate must be able to *fail* (ADR-0039).

On 2026-12-05 the project shipped a container that could not boot: ``python-docx`` was
imported at module level by ``infrastructure/export/docx.py`` (reached from
``application/bootstrap.py``), but declared only in the ``attachments`` extra, and the lean
image builds with ``WITH_ATTACHMENTS=0``. Nothing caught it — the dev venv had every extra
installed and no test imported the composition root.

``scripts/check_declared_deps.py`` turns that class of drift into a red gate. This module
pins the rules, so a later "fix" cannot quietly relax them:

* a module-level import of an extra-only distribution is a **finding**;
* the same import lazily (function body) or guarded (``try/except ImportError``) is fine —
  that is how the optional parsers degrade;
* an import with no distribution mapping or no declaration is a **finding**;
* a *feature* (``File``, ``EmailStr``, ``JWTVerifier``) needs its own distribution even
  though the import statement itself resolves;
* ``TYPE_CHECKING`` imports are type-only and never runtime;
* ``mcp_servers/`` is a second image whose declaration of record is its Dockerfile — an
  unpinned module-level import, an unjustified pin, or a missing feature pin is a finding.
"""

from __future__ import annotations

import importlib.util
import sys
import tomllib

from pathlib import Path
from types import ModuleType

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "check_declared_deps.py"
_PYPROJECT = _REPO_ROOT / "pyproject.toml"

#: Core dependencies this incident moved out of the ``attachments`` extra. A future edit that
#: pushes any of them back into an extra re-opens the boot failure, so the gate pins them.
_CORE_AFTER_ADR_0039 = ("python-docx", "python-multipart", "pyyaml", "pillow")


def _load_module() -> ModuleType:
    """Import ``scripts/check_declared_deps.py`` without making ``scripts`` a package."""
    spec = importlib.util.spec_from_file_location("check_declared_deps_under_test", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_declared_deps_under_test"] = module
    spec.loader.exec_module(module)
    return module


def _project(
    tmp_path: Path,
    *,
    dependencies: tuple[str, ...] = (),
    attachments: tuple[str, ...] = (),
) -> Path:
    """A minimal ``pyproject.toml`` with only the sections the gate reads."""
    lines = ["[project]", 'name = "probe"', 'version = "0.0.0"']
    lines.append("dependencies = [" + ", ".join(f'"{spec}"' for spec in dependencies) + "]")
    if attachments:
        lines.append("")
        lines.append("[project.optional-dependencies]")
        lines.append("attachments = [" + ", ".join(f'"{spec}"' for spec in attachments) + "]")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return pyproject


def _src(tmp_path: Path, source: str, *, name: str = "probe.py") -> Path:
    """A synthetic ``src/palatium_ai/<name>`` holding ``source``."""
    package = tmp_path / "src" / "palatium_ai"
    package.mkdir(parents=True, exist_ok=True)
    (package / name).write_text(source, encoding="utf-8")
    return tmp_path / "src"


def _mcp(
    tmp_path: Path,
    source: str,
    *,
    pins: tuple[str, ...] = ("fastmcp==4.1.3",),
) -> tuple[Path, Path]:
    """A synthetic ``mcp_servers/`` tree plus the Dockerfile that declares its packages."""
    root = tmp_path / "mcp_servers"
    root.mkdir(parents=True, exist_ok=True)
    (root / "probe.py").write_text(source, encoding="utf-8")
    dockerfile = tmp_path / "Dockerfile"
    continuations = " \\\n        ".join(f'"{pin}"' for pin in pins)
    dockerfile.write_text(
        f"FROM python:3.14-slim\nRUN pip install --no-cache-dir \\\n        {continuations} \\\n    && true\n",
        encoding="utf-8",
    )
    return root, dockerfile


# ── src/: static closure ────────────────────────────────────────────────────


def test_repository_passes_its_own_gate() -> None:
    module = _load_module()

    assert module.collect_findings(lean=False) == []


def test_the_four_incident_dependencies_are_core() -> None:
    """Regression pin: these are imported by the app, not only by an optional parser path."""
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    core = {spec.split()[0].split("(")[0].strip().lower() for spec in data["project"]["dependencies"]}
    attachments = {
        spec.split()[0].split("(")[0].strip().lower() for spec in data["project"]["optional-dependencies"]["attachments"]
    }

    missing = [name for name in _CORE_AFTER_ADR_0039 if name not in core]
    assert not missing, f"imported at module level but no longer a core dependency: {missing}"
    duplicates = [name for name in _CORE_AFTER_ADR_0039 if name in attachments]
    assert not duplicates, f"declared twice (core + attachments): {duplicates}"


def test_module_level_import_of_an_extra_is_a_finding(tmp_path: Path) -> None:
    """This is exactly the ``export/docx.py`` shape that broke the lean image."""
    module = _load_module()
    src = _src(tmp_path, "from docx import Document\n")
    pyproject = _project(tmp_path, attachments=("python-docx (>=1.1.0,<2.0.0)",))

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "python-docx" in findings[0]
    assert "module level" in findings[0]


def test_guarded_module_level_import_is_allowed(tmp_path: Path) -> None:
    """``try: import … except ImportError`` is the sanctioned optional-dependency idiom."""
    module = _load_module()
    src = _src(tmp_path, "try:\n    import docx\nexcept ImportError:\n    docx = None\n")
    pyproject = _project(tmp_path, attachments=("python-docx (>=1.1.0,<2.0.0)",))

    assert module.collect_findings(src, pyproject, lean=False) == []


def test_lazy_import_of_an_extra_is_allowed(tmp_path: Path) -> None:
    """The parsers import their extras inside the method that needs them."""
    module = _load_module()
    src = _src(tmp_path, "def load():\n    from docx import Document\n\n    return Document\n")
    pyproject = _project(tmp_path, attachments=("python-docx (>=1.1.0,<2.0.0)",))

    assert module.collect_findings(src, pyproject, lean=False) == []


def test_undeclared_import_is_a_finding(tmp_path: Path) -> None:
    module = _load_module()
    src = _src(tmp_path, "import docx\n")
    pyproject = _project(tmp_path)

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "not declared" in findings[0]


def test_unmapped_import_is_a_finding(tmp_path: Path) -> None:
    """An unmapped name is how a distribution reaches the image without anyone deciding."""
    module = _load_module()
    src = _src(tmp_path, "import totally_unknown_pkg\n")
    pyproject = _project(tmp_path)

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "no distribution mapping" in findings[0]


def test_type_checking_import_is_ignored(tmp_path: Path) -> None:
    """A type-only import never runs, so an extra is the correct home for it."""
    module = _load_module()
    src = _src(tmp_path, "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    import docx\n")
    pyproject = _project(tmp_path, attachments=("python-docx (>=1.1.0,<2.0.0)",))

    assert module.collect_findings(src, pyproject, lean=False) == []


def test_transitive_import_is_allowed_when_its_provider_is_core(tmp_path: Path) -> None:
    """``lxml`` is imported lazily and installed by python-docx, not declared on its own."""
    module = _load_module()
    src = _src(tmp_path, "def parse():\n    from lxml import etree\n\n    return etree\n")
    pyproject = _project(tmp_path, dependencies=("python-docx (>=1.1.0,<2.0.0)",))

    assert module.collect_findings(src, pyproject, lean=False) == []


def test_transitive_import_without_its_provider_is_a_finding(tmp_path: Path) -> None:
    """If python-docx leaves core, lxml is no longer guaranteed and the gate must say so."""
    module = _load_module()
    src = _src(tmp_path, "def parse():\n    from lxml import etree\n\n    return etree\n")
    pyproject = _project(tmp_path)

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "transitive of 'python-docx'" in findings[0]


def test_version_floor_pins_stay_declared() -> None:
    """``cryptography`` has no import; it is a floor for authlib and must not be dropped."""
    module = _load_module()

    assert module.policy_findings() == []


# ── src/: feature contracts (the import resolves, the feature does not) ─────


def test_fastapi_form_routes_require_python_multipart(tmp_path: Path) -> None:
    """``python-multipart`` has no import to discover: FastAPI fails when the router is built."""
    module = _load_module()
    src = _src(tmp_path, "from fastapi import APIRouter, File, UploadFile\n\nrouter = APIRouter()\n")
    pyproject = _project(tmp_path, dependencies=("fastapi (>=0.140.0,<0.150.0)",))

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "python-multipart" in findings[0]

    declared = _project(
        tmp_path,
        dependencies=("fastapi (>=0.140.0,<0.150.0)", "python-multipart (>=0.0.20,<0.1.0)"),
    )

    assert module.collect_findings(src, declared, lean=False) == []


def test_pydantic_emailstr_requires_email_validator(tmp_path: Path) -> None:
    """``EmailStr`` raises at model build unless email-validator is installed."""
    module = _load_module()
    src = _src(tmp_path, "from pydantic import BaseModel, EmailStr\n\n\nclass Probe(BaseModel):\n    mail: EmailStr\n")
    pyproject = _project(tmp_path, dependencies=("pydantic (>=2.13.0,<3.0.0)",))

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "email-validator" in findings[0]

    declared = _project(
        tmp_path,
        dependencies=("pydantic (>=2.13.0,<3.0.0)", "email-validator (>=2.3.0,<3.0.0)"),
    )

    assert module.collect_findings(src, declared, lean=False) == []


def test_jinja2_templates_require_jinja2(tmp_path: Path) -> None:
    """``fastapi.templating`` renders through jinja2, which is not a FastAPI dependency."""
    module = _load_module()
    src = _src(tmp_path, "from fastapi.templating import Jinja2Templates\n")
    pyproject = _project(tmp_path, dependencies=("fastapi (>=0.140.0,<0.150.0)",))

    findings = module.collect_findings(src, pyproject, lean=False)

    assert len(findings) == 1
    assert "jinja2" in findings[0]


def test_lazy_feature_may_live_in_an_extra(tmp_path: Path) -> None:
    """A feature imported inside a function still needs *a* declaration, an extra is enough."""
    module = _load_module()
    src = _src(tmp_path, "def render():\n    from fastapi.templating import Jinja2Templates\n\n    return Jinja2Templates\n")
    pyproject = _project(
        tmp_path,
        dependencies=("fastapi (>=0.140.0,<0.150.0)",),
        attachments=("jinja2 (>=3.1.0,<4.0.0)",),
    )

    assert module.collect_findings(src, pyproject, lean=False) == []


# ── mcp_servers/: second image, Dockerfile is the declaration of record ─────


def test_mcp_repository_passes_its_own_gate() -> None:
    module = _load_module()

    assert module.collect_mcp_findings() == []


def test_mcp_install_pins_reads_continuation_lines(tmp_path: Path) -> None:
    module = _load_module()
    _, dockerfile = _mcp(tmp_path, "import fastmcp\n", pins=("fastmcp==4.1.3", "pyjwt==2.15.0"))

    assert module.install_pins(dockerfile) == frozenset({"fastmcp", "pyjwt"})


def test_mcp_install_pins_ignores_prose_comments(tmp_path: Path) -> None:
    """The Dockerfile explains the pins in comments that themselves say ``pip install``."""
    module = _load_module()
    _, dockerfile = _mcp(tmp_path, "import fastmcp\n", pins=("fastmcp==4.1.3",))
    text = dockerfile.read_text(encoding="utf-8")
    dockerfile.write_text(
        "# This `pip install` is the declaration of record; see scripts/check_declared_deps.py.\n" + text,
        encoding="utf-8",
    )

    assert module.install_pins(dockerfile) == frozenset({"fastmcp"})


def test_mcp_module_level_unpinned_import_is_a_finding(tmp_path: Path) -> None:
    """The MCP image has its own pip list; ``pyproject.toml`` never covers it."""
    module = _load_module()
    root, dockerfile = _mcp(tmp_path, "import httpx\n")

    findings = module.collect_mcp_findings(root, dockerfile)

    assert any("httpx" in finding and "does not install it" in finding for finding in findings)
    # The reverse direction matters too: `fastmcp` is pinned but never imported now.
    assert any("fastmcp" in finding and "neither imported nor recorded" in finding for finding in findings)


def test_mcp_lazy_unpinned_import_is_allowed(tmp_path: Path) -> None:
    """``edms_adapter`` degrades without Pillow/pypdf/pytesseract instead of failing to boot."""
    module = _load_module()
    source = "import fastmcp\n\n\ndef extract():\n    import openpyxl\n\n    return openpyxl\n"
    root, dockerfile = _mcp(tmp_path, source)

    assert module.collect_mcp_findings(root, dockerfile) == []


def test_mcp_transitive_import_is_allowed_with_its_pinned_provider(tmp_path: Path) -> None:
    module = _load_module()
    source = "from fastapi import FastAPI\nimport pydantic\n"
    root, dockerfile = _mcp(tmp_path, source, pins=("fastapi==0.141.1",))

    assert module.collect_mcp_findings(root, dockerfile) == []


def test_mcp_transitive_import_without_its_pinned_provider_is_a_finding(tmp_path: Path) -> None:
    module = _load_module()
    source = "import pydantic\n"
    root, dockerfile = _mcp(tmp_path, source)

    findings = module.collect_mcp_findings(root, dockerfile)

    assert any("transitive of 'fastapi'" in finding for finding in findings)


def test_mcp_jwt_verifier_requires_pyjwt(tmp_path: Path) -> None:
    """``fastmcp``'s JWTVerifier imports ``jwt`` internally — the pin is not optional."""
    module = _load_module()
    source = "from fastmcp.server.auth.providers.jwt import JWTVerifier\n"
    root, dockerfile = _mcp(tmp_path, source)

    findings = module.collect_mcp_findings(root, dockerfile)

    assert any("pyjwt" in finding for finding in findings)

    _, with_pyjwt = _mcp(tmp_path, source, pins=("fastmcp==4.1.3", "pyjwt==2.15.0"))

    assert module.collect_mcp_findings(root, with_pyjwt) == []


def test_mcp_pin_without_import_or_runtime_reason_is_a_finding(tmp_path: Path) -> None:
    module = _load_module()
    root, dockerfile = _mcp(tmp_path, "import fastmcp\n", pins=("fastmcp==4.1.3", "requests==2.34.2"))

    findings = module.collect_mcp_findings(root, dockerfile)

    assert len(findings) == 1
    assert "requests" in findings[0]
    assert "neither imported nor recorded" in findings[0]


def test_mcp_domain_import_must_be_copied_into_the_image(tmp_path: Path) -> None:
    """The MCP image ships a subset of ``palatium_ai``; a missing COPY is a boot failure."""
    module = _load_module()
    domain = tmp_path / "src" / "palatium_ai" / "domain" / "mcp"
    domain.mkdir(parents=True, exist_ok=True)
    for init in (tmp_path / "src" / "palatium_ai", tmp_path / "src" / "palatium_ai" / "domain", domain):
        (init / "__init__.py").write_text("", encoding="utf-8")
    (domain / "probe_schemas.py").write_text("LIMIT = 1\n", encoding="utf-8")
    source = "import fastmcp\nfrom palatium_ai.domain.mcp.probe_schemas import LIMIT\n"
    root, dockerfile = _mcp(tmp_path, source)

    findings = module.collect_mcp_findings(root, dockerfile)

    assert any("does not COPY src/palatium_ai/domain/mcp/probe_schemas.py" in finding for finding in findings)

    text = dockerfile.read_text(encoding="utf-8")
    text += (
        "COPY src/palatium_ai/__init__.py /app/src/palatium_ai/__init__.py\n"
        "COPY src/palatium_ai/domain/__init__.py /app/src/palatium_ai/domain/__init__.py\n"
        "COPY src/palatium_ai/domain/mcp/__init__.py /app/src/palatium_ai/domain/mcp/__init__.py\n"
        "COPY src/palatium_ai/domain/mcp/probe_schemas.py /app/src/palatium_ai/domain/mcp/probe_schemas.py\n"
    )
    dockerfile.write_text(text, encoding="utf-8")

    assert module.collect_mcp_findings(root, dockerfile) == []


def test_mcp_vendored_tree_is_out_of_scope(tmp_path: Path) -> None:
    """``edms-ai-assistant`` carries requirements.txt and is never copied into this image."""
    module = _load_module()
    root, dockerfile = _mcp(tmp_path, "import fastmcp\n")
    vendored = root / "edms" / "edms-ai-assistant"
    vendored.mkdir(parents=True, exist_ok=True)
    (vendored / "heisenberg.py").write_text("import torch\n", encoding="utf-8")

    assert module.collect_mcp_findings(root, dockerfile) == []


# ── uv resolution (skipped without uv) ─────────────────────────────────────


def test_lean_export_covers_every_module_level_import() -> None:
    """The runtime image (``--no-default-groups``) must satisfy what ``src/`` imports eagerly."""
    module = _load_module()
    lean = module.lean_distributions()
    if lean is None:
        import pytest

        pytest.skip("uv is not on PATH; the lean closure is checked in scripts/ci_quality.py")

    module_level = {
        module._IMPORT_TO_DIST[item.module]  # the mapping is the assertion target
        for item in module.find_imports()
        if item.scope == "module" and item.module in module._IMPORT_TO_DIST
    }
    assert not sorted(module_level - lean), (
        f"declared core dependencies missing from `uv export --no-default-groups`: {sorted(module_level - lean)}"
    )
