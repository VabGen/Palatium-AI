#!/usr/bin/env python3
"""Runtime dependency closure: every direct import must be declared where it is installed.

Why this exists
---------------
``pyproject.toml`` and the code drifted on 2026-12-05. ``infrastructure/export/docx.py``
imports ``docx`` at module level, ``application/bootstrap.py`` imports that exporter, and
``palatium_ai.main`` is the container entrypoint — yet ``python-docx`` was declared only in
the ``attachments`` extra. A lean image (``Dockerfile`` default ``WITH_ATTACHMENTS=0``) built
fine and then died on the first import of ``palatium_ai.main``. The same drift hid two more:

* ``pyyaml`` — module-level in ``domain/skills/frontmatter.py`` and
  ``application/orchestration/policy.py`` (imported from ``presentation/app.py``), declared
  only in the ``test`` group, present in the image purely as a litellm/fastmcp transitive;
* ``python-multipart`` — FastAPI raises at router construction for the ``File``/``Form``
  routes in ``presentation/api/routers/skills.py``; it arrived only via ``fastmcp → mcp``.

The rule this gate enforces (ADR-0039):

* a **module-level** import in ``src/`` must be a direct ``[project.dependencies]`` entry,
  because the module is loaded by the app in the lean runtime image;
* a **guarded** (module-level ``try: … except ImportError``) or **lazy** (function/class body)
  import may live in an extra or a dependency group — the caller is expected to degrade with
  an actionable error;
* every other import must be declared *somewhere* or be listed below with a reason;
* an import that **is** declared but whose feature needs another distribution
  (``File`` → ``python-multipart``, ``EmailStr`` → ``email-validator``,
  ``JWTVerifier`` → ``pyjwt``) is checked too: the feature is what fails at runtime, not the
  import statement;
* ``mcp_servers/`` is a **separate image** (``mcp_servers/Dockerfile``, own ``pip install``):
  its closure is checked against those pins, not against ``pyproject.toml``.

Passes:

1. static — parse ``pyproject.toml`` + ``src/**/*.py``, then ``mcp_servers/**`` against its
   own Dockerfile pins (always runs);
2. lean — compare module-level imports with ``uv export --frozen --no-default-groups``, i.e.
   exactly what the runtime image installs (runs when ``uv`` is on ``PATH``; ``--no-lean``
   skips it). This catches a core requirement that an environment marker removes from the
   image even though pyproject declares it.

Run: ``uv run python scripts/check_declared_deps.py`` — step 7b of ``scripts/ci_quality.py``.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
import tomllib

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_PYPROJECT = _ROOT / "pyproject.toml"
_MCP_ROOT = _ROOT / "mcp_servers"
_MCP_DOCKERFILE = _MCP_ROOT / "Dockerfile"
_LOCAL_PACKAGES = frozenset({"palatium_ai", "mcp_servers"})

#: Where an import sits, which decides whether an optional declaration is enough.
Scope = Literal["module", "guarded", "lazy"]

#: Import name → distribution name. Explicit on purpose: ``importlib.metadata`` can only
#: answer for what happens to be installed, and this gate must also run in a lean venv.
_IMPORT_TO_DIST: dict[str, str] = {
    "PIL": "pillow",
    "aiohttp": "aiohttp",
    "asyncpg": "asyncpg",
    "consul": "py-consul",
    "cryptography": "cryptography",
    "deepeval": "deepeval",
    "docx": "python-docx",
    "fastapi": "fastapi",
    "fastmcp": "fastmcp",
    "fitz": "pymupdf",
    "fluent": "fluent-runtime",
    "fpdf": "fpdf2",
    "graphiti_core": "graphiti-core",
    "httpx": "httpx",
    "json_repair": "json-repair",
    "jsonschema": "jsonschema",
    "jwt": "pyjwt",
    "langchain_core": "langchain-core",
    "langgraph": "langgraph",
    "litellm": "litellm",
    "lxml": "lxml",
    "mcp": "mcp",
    "minio": "minio",
    "neo4j": "neo4j",
    "openai": "openai",
    "openpyxl": "openpyxl",
    "opentelemetry": "opentelemetry-api",
    "pgvector": "pgvector",
    "prometheus_client": "prometheus-client",
    "psycopg": "psycopg",
    "psycopg_pool": "psycopg",
    "pydantic": "pydantic",
    "pydantic_core": "pydantic-core",
    "pydantic_settings": "pydantic-settings",
    "pypdf": "pypdf",
    "pytesseract": "pytesseract",
    "pytest": "pytest",
    "redis": "redis",
    "sqlalchemy": "sqlalchemy",
    "starlette": "starlette",
    "structlog": "structlog",
    "tenacity": "tenacity",
    "uvicorn": "uvicorn",
    "yaml": "pyyaml",
}


@dataclass(frozen=True)
class Transitive:
    """A direct import guaranteed only by another declared distribution."""

    provider: str
    reason: str


#: Imported directly, but never declared on its own: the pin that guarantees it is the
#: parent. ``provider`` is asserted to be a core dependency (and to be in the lean closure),
#: so the parent cannot be dropped while the child is still imported.
_TRANSITIVE: dict[str, Transitive] = {
    "pydantic-core": Transitive(
        provider="pydantic",
        reason="compiled core; pydantic refuses to load without it",
    ),
    "lxml": Transitive(
        provider="python-docx",
        reason="DOCX parsing imports lxml directly; python-docx (core) requires it",
    ),
}

#: Declared outside ``pyproject.toml`` on purpose, with a pointer to the record.
_EXTERNAL_OK: dict[str, str] = {
    # Eval-only SDK: adding it to the lock downgrades click/rich for the image (measured), and
    # ``tests/unit/test_prompt_evals_workflow.py`` already pins the "never a group" rule.
    "deepeval": ".github/workflows/prompt-evals.yml env.DEEPEVAL_VERSION (uv pip install, eval job only)",
}

#: Declared in ``pyproject.toml`` without a direct import: an intentional version floor.
#: The gate asserts the pin is still core, so a "clean up unused deps" PR cannot drop it
#: silently; the reason names the consumer that would then float to its own minimum.
_PIN_ONLY: dict[str, str] = {
    "cryptography": "authlib (fastmcp JWT/OAuth) uses it; the pin is the crypto version floor",
}

#: Modules loaded only by a tool, never by the app: a group-only dependency is correct there.
_TOOL_ONLY: dict[str, str] = {
    "src/palatium_ai/application/agents/evals/hardening/pytest_plugin.py": (
        "pytest plugin entry point (-p), not imported by the app"
    ),
}


@dataclass(frozen=True)
class Feature:
    """A distribution an imported *name* needs but does not declare through its own metadata.

    ``from fastapi import File`` imports fine without ``python-multipart``; the failure is a
    ``RuntimeError`` when the router is built. Same for ``pydantic.EmailStr`` (raises
    ``ImportError`` at model build) and ``fastmcp``'s ``JWTVerifier`` (imports ``jwt``
    internally). These have no ``import`` statement to discover, so they are spelled here.
    """

    module: str
    names: frozenset[str]
    distribution: str
    reason: str

    def matches(self, item: Found) -> bool:
        """True when ``item`` is this feature's import (exact module or a submodule)."""
        if item.dotted != self.module and not item.dotted.startswith(f"{self.module}."):
            return False
        return not self.names or bool(item.names & self.names)


_FEATURES: tuple[Feature, ...] = (
    Feature(
        module="fastapi",
        names=frozenset({"File", "Form", "UploadFile"}),
        distribution="python-multipart",
        reason="FastAPI refuses to build the router without the multipart parser",
    ),
    Feature(
        module="pydantic",
        names=frozenset({"EmailStr"}),
        distribution="email-validator",
        reason="EmailStr validates through email-validator; the model build raises otherwise",
    ),
    Feature(
        module="fastapi.templating",
        names=frozenset(),
        distribution="jinja2",
        reason="Jinja2Templates renders through jinja2",
    ),
    Feature(
        module="fastmcp.server.auth.providers.jwt",
        names=frozenset({"JWTVerifier"}),
        distribution="pyjwt",
        reason="fastmcp's JWTVerifier decodes tokens with pyjwt",
    ),
)


@dataclass(frozen=True)
class Declared:
    """Distribution names split by where pyproject declares them."""

    core: frozenset[str]
    optional: frozenset[str]


@dataclass(frozen=True)
class Found:
    """One import discovered in the tree."""

    module: str
    dotted: str
    names: frozenset[str]
    path: str
    line: int
    scope: Scope


def _normalise(name: str) -> str:
    """PEP 503 normalisation: ``python_docx``, ``Python.Docx`` and ``python-docx`` agree."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_name(spec: str) -> str:
    """Distribution name from a PEP 508 requirement string (extras/markers/specifiers cut)."""
    match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", spec.strip())
    if match is None:
        msg = f"unparsable requirement: {spec!r}"
        raise ValueError(msg)
    return _normalise(match.group(0))


def _group_members(groups: dict[str, list[object]], name: str, seen: frozenset[str]) -> set[str]:
    """Flatten a dependency group, following ``{include-group = …}`` edges."""
    if name in seen:
        return set()
    members: set[str] = set()
    for entry in groups.get(name, []):
        if isinstance(entry, str):
            members.add(_requirement_name(entry))
        elif isinstance(entry, dict) and "include-group" in entry:
            members |= _group_members(groups, str(entry["include-group"]), seen | {name})
    return members


def declared_distributions(pyproject: Path = _PYPROJECT) -> Declared:
    """Core and optional (extras + groups) distribution names from ``pyproject.toml``."""
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data.get("project", {})
    core = frozenset(_requirement_name(spec) for spec in project.get("dependencies", []))
    optional: set[str] = set()
    for specs in project.get("optional-dependencies", {}).values():
        optional |= {_requirement_name(spec) for spec in specs}
    groups = data.get("dependency-groups", {})
    for group in groups:
        optional |= _group_members(groups, group, frozenset())
    return Declared(core=core, optional=frozenset(optional))


def _imports(node: ast.AST) -> list[tuple[str, frozenset[str]]]:
    """``(dotted module, imported names)`` for an import statement; relative imports dropped."""
    if isinstance(node, ast.Import):
        return [(alias.name, frozenset()) for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        if node.level or node.module is None:
            return []
        return [(node.module, frozenset(alias.name for alias in node.names))]
    return []


def _is_type_checking(test: ast.expr) -> bool:
    """``if TYPE_CHECKING:`` bodies never run — a type-only import is not a runtime import."""
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def _append(out: list[Found], node: ast.AST, path: str, scope: Scope) -> None:
    """Record every import statement of ``node`` with its position."""
    out.extend(
        Found(
            module=dotted.split(".")[0],
            dotted=dotted,
            names=names,
            path=path,
            line=getattr(node, "lineno", 0),
            scope=scope,
        )
        for dotted, names in _imports(node)
    )


def _walk_body(body: list[ast.stmt], scope: Scope, path: str, out: list[Found]) -> None:
    """Collect imports from one statement list, tracking module/guarded/lazy position."""
    for node in body:
        _append(out, node, path, scope)
        if isinstance(node, ast.Try):
            # A module-level try/except ImportError is the "optional dependency" idiom.
            _walk_body(node.body, "guarded", path, out)
            for handler in node.handlers:
                _walk_body(handler.body, "lazy", path, out)
            _walk_body(node.orelse, scope, path, out)
            _walk_body(node.finalbody, scope, path, out)
        elif isinstance(node, ast.If):
            if _is_type_checking(node.test):
                continue
            _walk_body(node.body, scope, path, out)
            _walk_body(node.orelse, scope, path, out)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Match)):
            for field in ("body", "orelse", "finalbody"):
                nested = getattr(node, field, None)
                if isinstance(nested, list):
                    _walk_body(nested, scope, path, out)
            for case in getattr(node, "cases", []):
                _walk_body(case.body, scope, path, out)
        elif isinstance(node, ast.ClassDef):
            # A class body executes at import time; only its methods are lazy.
            _walk_body(node.body, scope, path, out)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for inner in ast.walk(node):
                _append(out, inner, path, "lazy")


def find_imports(
    root: Path = _SRC,
    *,
    base: Path | None = None,
    excluded: frozenset[str] = frozenset(),
    keep_platform: bool = False,
) -> list[Found]:
    """Third-party imports under ``root`` with scope; ``excluded`` matches path components.

    ``keep_platform`` keeps ``palatium_ai`` imports too: the MCP image ships a *subset* of the
    platform package, so its imports must be checked against the Dockerfile ``COPY`` list.
    """
    stdlib = set(sys.stdlib_module_names)
    anchor = base if base is not None else root.parent
    found: list[Found] = []
    for path in sorted(root.rglob("*.py")):
        if excluded & set(path.parts):
            continue
        relative = path.relative_to(anchor).as_posix()
        tree = ast.parse(path.read_bytes().decode("utf-8"), filename=relative)
        collected: list[Found] = []
        _walk_body(tree.body, "module", relative, collected)
        found.extend(
            item
            for item in collected
            if item.module not in stdlib
            and item.module != "mcp_servers"
            and (keep_platform or item.module not in _LOCAL_PACKAGES)
        )
    return found


def lean_distributions() -> frozenset[str] | None:
    """Distribution names the runtime image installs; ``None`` when ``uv`` is unavailable."""
    uv = shutil.which("uv")
    if uv is None:
        return None
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [uv, "export", "--frozen", "--no-default-groups", "--no-emit-project", "--format", "requirements-txt"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        msg = f"uv export failed: {completed.stderr.strip() or completed.stdout.strip()}"
        raise SystemExit(msg)
    names: set[str] = set()
    for line in completed.stdout.splitlines():
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)==[^\s\\]+", line)
        if match:
            names.add(_normalise(match.group(1)))
    return frozenset(names)


def _features_for(item: Found) -> list[Feature]:
    """Features triggered by one import statement."""
    return [feature for feature in _FEATURES if feature.matches(item)]


def _feature_findings(
    items: Iterable[Found],
    *,
    accepted: frozenset[str],
    optional: frozenset[str],
    tool_only: frozenset[str],
) -> set[str]:
    """Feature → distribution findings, with the same module-level rule as imports."""
    findings: set[str] = set()
    for item in items:
        for feature in _features_for(item):
            dist = feature.distribution
            if dist in accepted:
                continue
            if dist in optional:
                if item.scope == "module" and item.path not in tool_only:
                    findings.add(
                        f"{item.path}:{item.line}: {feature.reason} — {dist!r} is declared only as an optional "
                        "extra/group; move it to [project.dependencies] or import the feature lazily"
                    )
                continue
            findings.add(f"{item.path}:{item.line}: {feature.reason} — {dist!r} is not declared in pyproject.toml")
    return findings


def collect_findings(src: Path = _SRC, pyproject: Path = _PYPROJECT, *, lean: bool = True) -> list[str]:
    """Static + lean closure findings for the app; an empty list means the contract holds."""
    declared = declared_distributions(pyproject)
    lean_names = lean_distributions() if lean else None
    findings: set[str] = set()
    items = find_imports(src)
    for item in items:
        where = f"{item.path}:{item.line}"
        dist = _IMPORT_TO_DIST.get(item.module)
        if dist is None:
            findings.add(
                f"{where}: no distribution mapping for import {item.module!r} — add it to "
                "_IMPORT_TO_DIST (an unmapped import is how python-docx reached the image undeclared)"
            )
            continue
        if dist in declared.core:
            if lean_names is not None and dist not in lean_names:
                findings.add(
                    f"{where}: {item.module!r} ({dist}) is declared in [project.dependencies] but "
                    "`uv export --no-default-groups` does not install it — check environment markers"
                )
            continue
        if dist in declared.optional:
            if item.scope == "module" and item.path not in _TOOL_ONLY:
                findings.add(
                    f"{where}: {item.module!r} ({dist}) is imported at module level but declared only as an "
                    "optional extra/group — move it to [project.dependencies] or import it lazily"
                )
            continue
        transitive = _TRANSITIVE.get(dist)
        if transitive is not None:
            if transitive.provider not in declared.core:
                findings.add(
                    f"{where}: {item.module!r} ({dist}) is treated as transitive of {transitive.provider!r}, "
                    "but that provider is not a core dependency"
                )
            elif lean_names is not None and transitive.provider not in lean_names:
                findings.add(
                    f"{where}: {item.module!r} ({dist}) relies on {transitive.provider!r}, which "
                    "`uv export --no-default-groups` does not install"
                )
            continue
        if dist in _EXTERNAL_OK:
            continue
        findings.add(
            f"{where}: {item.module!r} ({dist}) is imported but not declared in pyproject.toml "
            "(directly, as an extra, or as a dependency group)"
        )
    findings |= _feature_findings(
        items,
        accepted=declared.core,
        optional=declared.optional,
        tool_only=frozenset(_TOOL_ONLY),
    )
    for path, reason in _TOOL_ONLY.items():
        if not (_ROOT / path).exists():
            findings.add(f"{path}: stale _TOOL_ONLY entry ({reason}) — remove it")
    return sorted(findings)


def policy_findings(declared: Declared | None = None) -> list[str]:
    """Repository policy assertions that are not about a single import.

    A ``_PIN_ONLY`` entry (``cryptography``) is a deliberate version floor with no import.
    It must stay in ``[project.dependencies]``: a "clean up unused deps" PR must not be able
    to float the floor silently.
    """
    declared = declared if declared is not None else declared_distributions()
    return [
        f"pyproject: {dist!r} was a documented version floor ({reason}) but is no longer core"
        for dist, reason in _PIN_ONLY.items()
        if dist not in declared.core
    ]


# ---------------------------------------------------------------------------
# mcp_servers/ — separate image, separate declaration of record (its Dockerfile pins)
# ---------------------------------------------------------------------------

#: Vendored trees inside the MCP image: they carry their own requirements files and are not
#: installed by ``mcp_servers/Dockerfile`` (it copies only ``mcp_servers/${MCP_NAME}/``).
_MCP_EXCLUDED = frozenset({"edms-ai-assistant", "JavaEdms", "__pycache__"})

#: Imported directly by shipped MCP code but installed as a dependency of a pinned package.
_MCP_TRANSITIVE: dict[str, str] = {
    "mcp": "fastmcp",
    "pydantic": "fastapi",
    "starlette": "fastapi",
}

#: Declared with a pin but reached through the container CMD, not through an import.
_MCP_RUNTIME_ONLY: dict[str, str] = {
    "uvicorn": "entrypoint command (``uvicorn ${MCP_MODULE}:app``), never imported",
}


def install_pins(dockerfile: Path = _MCP_DOCKERFILE) -> frozenset[str]:
    """Distribution names from the ``pip install`` line of the MCP image.

    Comment lines are skipped: the Dockerfile documents *why* each pin exists, and that prose
    mentions ``pip install`` itself (a naive ``"pip install" in line`` matched the comment and
    parsed zero pins — caught by ``test_mcp_repository_passes_its_own_gate``).
    """
    text = dockerfile.read_text(encoding="utf-8")
    logical = re.sub(r"\\\n\s*", " ", text)
    for line in logical.splitlines():
        if line.lstrip().startswith("#") or "pip install" not in line:
            continue
        segment = line.split("pip install", 1)[1].split("&&", 1)[0]
        pins = frozenset(_requirement_name(token) for token in re.findall(r'"([^"]+)"', segment))
        if not pins:
            msg = f"`pip install` in {dockerfile} declares no pinned distributions"
            raise SystemExit(msg)
        return pins
    msg = f"no `pip install` command in {dockerfile}"
    raise SystemExit(msg)


def _copy_paths(dotted: str) -> tuple[str, ...]:
    """Image paths an import of ``dotted`` needs: every ancestor ``__init__`` + the module."""
    parts = dotted.split(".")
    paths: list[str] = []
    prefix = "src"
    for index, part in enumerate(parts):
        prefix = f"{prefix}/{part}"
        paths.append(f"{prefix}.py" if index == len(parts) - 1 else f"{prefix}/__init__.py")
    return tuple(paths)


def dockerfile_copy_sources(text: str) -> frozenset[str]:
    """Source paths of ``COPY`` instructions (comments cannot satisfy the contract)."""
    joined = re.sub(r"\\\n\s*", " ", text)
    sources: set[str] = set()
    for line in joined.splitlines():
        match = re.match(r"\s*COPY\s+(?:--\S+\s+)*(\S+)\s+\S+", line)
        if match:
            sources.add(match.group(1))
    return frozenset(sources)


def collect_mcp_domain_findings(
    root: Path = _MCP_ROOT,
    dockerfile: Path = _MCP_DOCKERFILE,
) -> list[str]:
    """Every ``palatium_ai`` import must be copied into the MCP image, or boot fails.

    The MCP Dockerfile ships a *subset* of ``src/palatium_ai`` (``domain/mcp`` schemas only).
    ``COPY mcp_servers/…`` therefore says nothing about the platform imports: a new
    ``from palatium_ai.domain.mcp.foo import …`` without a matching ``COPY`` is a runtime
    ``ModuleNotFoundError`` the rest of the gate cannot see.
    """
    copied = dockerfile_copy_sources(dockerfile.read_text(encoding="utf-8"))
    base = root.parent
    findings: set[str] = set()
    for item in find_imports(root, base=base, excluded=_MCP_EXCLUDED, keep_platform=True):
        if item.module != "palatium_ai":
            continue
        required = list(_copy_paths(item.dotted))
        required.extend(_copy_paths(f"{item.dotted}.{name}")[-1] for name in item.names)
        for path in required:
            if not (base / path).exists():
                # A name from ``from … import Name`` that is not a module: nothing to copy.
                continue
            if path not in copied:
                findings.add(f"{item.path}:{item.line}: imports {item.dotted!r}, but mcp_servers/Dockerfile does not COPY {path}")
    return sorted(findings)


def collect_mcp_findings(
    root: Path = _MCP_ROOT,
    dockerfile: Path = _MCP_DOCKERFILE,
) -> list[str]:
    """Closure findings for the MCP image; ``[]`` means every import is installed by its pins."""
    pins = install_pins(dockerfile)
    items = find_imports(root, base=root.parent, excluded=_MCP_EXCLUDED)
    findings: set[str] = set()
    justified: set[str] = set()
    for item in items:
        where = f"{item.path}:{item.line}"
        dist = _IMPORT_TO_DIST.get(item.module)
        if dist is None:
            findings.add(
                f"{where}: no distribution mapping for import {item.module!r} — add it to _IMPORT_TO_DIST "
                "or record a degrade path"
            )
            continue
        justified.add(dist)
        if dist in pins:
            continue
        transitive = _MCP_TRANSITIVE.get(dist)
        if transitive is not None:
            if transitive not in pins:
                findings.add(
                    f"{where}: {item.module!r} ({dist}) is treated as transitive of {transitive!r}, "
                    "which mcp_servers/Dockerfile does not pin"
                )
            continue
        if item.scope == "module":
            findings.add(
                f"{where}: {item.module!r} ({dist}) is imported at module level but mcp_servers/Dockerfile "
                "does not install it — pin it or import it lazily"
            )
    for item in items:
        for feature in _features_for(item):
            justified.add(feature.distribution)
            if feature.distribution not in pins:
                findings.add(
                    f"{item.path}:{item.line}: {feature.reason} — mcp_servers/Dockerfile does not pin {feature.distribution!r}"
                )
    justified |= set(_MCP_RUNTIME_ONLY)
    for pin in sorted(pins - justified):
        findings.add(
            f"mcp_servers/Dockerfile: pin {pin!r} is neither imported nor recorded as runtime-only "
            "— remove it or add it to _MCP_RUNTIME_ONLY with a reason"
        )
    findings.update(collect_mcp_domain_findings(root, dockerfile))
    return sorted(findings)


def main(argv: list[str] | None = None) -> int:
    """Print the verdict; exit 1 on any finding."""
    args = argv if argv is not None else sys.argv[1:]
    findings = collect_findings(lean="--no-lean" not in args)
    findings += policy_findings()
    findings += collect_mcp_findings()
    if findings:
        print(f"declared deps gate FAIL ({len(findings)} finding(s)):")
        for finding in sorted(findings):
            print(f"  - {finding}")
        return 1
    declared = declared_distributions()
    print(
        "declared deps: OK "
        f"({len(declared.core)} core, {len(declared.optional)} optional, "
        f"{len(_IMPORT_TO_DIST)} import mappings, {len(install_pins())} mcp pins)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
