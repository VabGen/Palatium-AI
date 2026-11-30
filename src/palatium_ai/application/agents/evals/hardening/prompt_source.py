# src/palatium_ai/application/agents/evals/hardening/prompt_source.py

"""Load a prompt module from a git blob and swap it in for every import site.

Why the working tree is not enough: the baseline must describe a *fixed* commit
(MASTER_PLAN §9.3), while the working tree may already hold the new prompt text. Reading
``git show <sha>:<path>`` gives that text without touching a single file, and the AST
sweep below finds every module that bound the constant — a swap that only patches the
defining module would leave ``from ... import CONST`` call sites on the new text
(§9.5).
"""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Literal

from palatium_ai.core.logging import get_logger

logger = get_logger(__name__)

SiteKind = Literal["direct", "module_alias", "star"]

#: Directories whose imports of a prompt module are patched. ``tests`` is here on
#: purpose: ``tests/live/test_formatter_structured_smoke.py`` imports the system prompt
#: by name, so a baseline that skipped it would run the new text through the old path.
_SCANNED_DIRECTORIES: tuple[str, ...] = ("src", "tests", "scripts")


class PromptSourceError(RuntimeError):
    """The requested prompt text cannot be read or cannot be swapped reliably."""


class PromptSubstitutionError(RuntimeError):
    """A call site still holds the text that was supposed to be replaced."""


@dataclass(frozen=True, slots=True)
class ImportSite:
    """One module-level binding of a swapped prompt name (or a form we cannot patch)."""

    relative_path: str
    line: int
    dotted_module: str
    local_name: str
    imported_name: str
    kind: SiteKind

    def render(self) -> str:
        detail = f"{self.imported_name}" if self.imported_name else self.kind
        return f"{self.relative_path}:{self.line} binds {self.local_name} <- {detail}"


@dataclass(frozen=True, slots=True)
class PromptVariant:
    """Prompt values for one side of a comparison (``git`` ref or the working tree)."""

    label: str
    module: ModuleType
    values: Mapping[str, object]

    def string_value(self, name: str) -> str | None:
        value = self.values.get(name)
        return value if isinstance(value, str) else None


def find_repo_root(start: Path) -> Path:
    """Walk up until a ``.git`` entry (file or dir) is found."""
    for candidate in (start, *start.parents):
        if (candidate / ".git").exists():
            return candidate
    msg = f"not inside a git repository: {start}"
    raise PromptSourceError(msg)


def run_git(repo_root: Path, *args: str) -> str:
    """Run a read-only git command and return stdout.

    Raises:
        PromptSourceError: the command failed (missing ref, unreadable object...).
    """
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell, read-only git
        ["git", *args],  # noqa: S607 - git is resolved from PATH by design
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        msg = f"git {' '.join(args)} failed: {completed.stderr.strip() or completed.returncode}"
        raise PromptSourceError(msg)
    return completed.stdout


def resolve_commit(repo_root: Path, ref: str) -> str:
    """Full commit SHA for ``ref``; fail-closed when the object is not a commit."""
    return run_git(repo_root, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()


def blob_text(repo_root: Path, ref: str, relative_path: str) -> str:
    """Exact blob content of ``relative_path`` at ``ref`` (no checkout, no CRLF rewrite)."""
    return run_git(repo_root, "show", f"{ref}:{relative_path}")


def module_name_for(relative_path: str) -> str:
    """Dotted import name for a file under ``src/`` (``src/palatium_ai/...`` → ``palatium_ai...``)."""
    parts = Path(relative_path).with_suffix("").parts
    if not parts or parts[0] != "src":
        msg = f"prompt module must live under src/: {relative_path}"
        raise PromptSourceError(msg)
    return ".".join(parts[1:])


def load_module_from_source(name: str, source: str, *, filename: str) -> ModuleType:
    """Execute a module body without writing a file and without touching ``sys.modules``."""
    module = ModuleType(name)
    module.__dict__["__file__"] = filename
    module.__dict__["__name__"] = name
    try:
        code = compile(source, filename, "exec")
    except SyntaxError as exc:  # pragma: no cover - a broken git blob is a real finding
        msg = f"cannot compile prompt module {filename}: {exc}"
        raise PromptSourceError(msg) from exc
    exec(code, module.__dict__)  # noqa: S102 - our own repository file, read from git
    return module


def variant_from_ref(
    repo_root: Path,
    *,
    ref: str,
    relative_path: str,
    names: tuple[str, ...],
    label: str,
) -> PromptVariant:
    """Load the named values from the prompt module as it was at ``ref``."""
    source = blob_text(repo_root, ref, relative_path)
    module = load_module_from_source(
        f"{module_name_for(relative_path)}.__eval_{label}",
        source,
        filename=f"<git:{ref}>:{relative_path}",
    )
    values: dict[str, object] = {}
    missing: list[str] = []
    for name in names:
        if name not in module.__dict__:
            missing.append(name)
            continue
        values[name] = module.__dict__[name]
    if missing:
        msg = f"{ref}:{relative_path} does not define {', '.join(missing)}"
        raise PromptSourceError(msg)
    return PromptVariant(label=label, module=module, values=values)


def variant_from_working_tree(*, relative_path: str, names: tuple[str, ...], label: str) -> PromptVariant:
    """Load the named values from the module that is already imported from the tree."""
    module = importlib.import_module(module_name_for(relative_path))
    values: dict[str, object] = {}
    missing: list[str] = []
    for name in names:
        if name not in module.__dict__:
            missing.append(name)
            continue
        values[name] = module.__dict__[name]
    if missing:
        msg = f"working tree {relative_path} does not define {', '.join(missing)}"
        raise PromptSourceError(msg)
    return PromptVariant(label=label, module=module, values=values)


def _package_parts(repo_root: Path, path: Path) -> list[str]:
    """Module parts of a file, with ``src/`` stripped (it is a path prefix, not a package)."""
    parts = list(path.relative_to(repo_root).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    return parts


def _resolve_import(repo_root: Path, path: Path, node: ast.ImportFrom) -> str | None:
    """Absolute dotted module of an ``ImportFrom`` (relative imports resolved)."""
    if node.level == 0:
        return node.module
    parts = _package_parts(repo_root, path)
    package = parts if path.name == "__init__.py" else parts[:-1]
    base = package[: len(package) - (node.level - 1)] if node.level > 1 else package
    if not base:
        return None
    if node.module:
        return ".".join([*base, *node.module.split(".")])
    return ".".join(base)


def _dotted_for_path(repo_root: Path, path: Path) -> str:
    return ".".join(_package_parts(repo_root, path))


def _module_alias_leaf(target_module: str) -> str:
    return target_module.rsplit(".", 1)[-1]


def discover_import_sites(
    repo_root: Path,
    *,
    target_module: str,
    names: tuple[str, ...],
) -> tuple[ImportSite, ...]:
    """Every module-level binding of ``names`` imported from ``target_module``.

    ``kind="star"`` and unknown forms are reported too, so the caller can refuse instead
    of silently leaving a call site on the other prompt text.
    """
    wanted = frozenset(names)
    leaf = _module_alias_leaf(target_module)
    sites: list[ImportSite] = []
    for directory in _SCANNED_DIRECTORIES:
        root = repo_root / directory
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            relative_path = path.relative_to(repo_root).as_posix()
            dotted = _dotted_for_path(repo_root, path)
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except (OSError, SyntaxError) as exc:  # pragma: no cover - broken source is fatal elsewhere
                msg = f"cannot parse {relative_path}: {exc}"
                raise PromptSourceError(msg) from exc
            sites.extend(
                _sites_in_tree(
                    tree,
                    repo_root=repo_root,
                    path=path,
                    relative_path=relative_path,
                    dotted_module=dotted,
                    target_module=target_module,
                    leaf=leaf,
                    wanted=wanted,
                ),
            )
    return tuple(sites)


def _direct_sites(
    node: ast.ImportFrom,
    *,
    relative_path: str,
    dotted_module: str,
    wanted: frozenset[str],
) -> list[ImportSite]:
    """Bindings of the swapped names from the defining module itself (star included)."""
    sites: list[ImportSite] = []
    for alias in node.names:
        if alias.name == "*":
            sites.append(
                ImportSite(
                    relative_path=relative_path,
                    line=node.lineno,
                    dotted_module=dotted_module,
                    local_name="*",
                    imported_name="*",
                    kind="star",
                ),
            )
            continue
        if alias.name not in wanted:
            continue
        sites.append(
            ImportSite(
                relative_path=relative_path,
                line=node.lineno,
                dotted_module=dotted_module,
                local_name=alias.asname or alias.name,
                imported_name=alias.name,
                kind="direct",
            ),
        )
    return sites


def _alias_site(
    node: ast.ImportFrom,
    *,
    resolved: str,
    target_module: str,
    leaf: str,
    relative_path: str,
    dotted_module: str,
) -> ImportSite | None:
    """``from ...agents.analyst import prompts`` — patched via the module object.

    Recorded so the report shows the site instead of hiding it: the override refuses
    this form rather than silently leaving the call site on the other prompt text.
    """
    if resolved.rsplit(".", 1)[0] != target_module.rsplit(".", 1)[0]:
        return None
    for alias in node.names:
        if alias.name != leaf:
            continue
        return ImportSite(
            relative_path=relative_path,
            line=node.lineno,
            dotted_module=dotted_module,
            local_name=alias.asname or alias.name,
            imported_name="",
            kind="module_alias",
        )
    return None


def _sites_in_tree(
    tree: ast.Module,
    *,
    repo_root: Path,
    path: Path,
    relative_path: str,
    dotted_module: str,
    target_module: str,
    leaf: str,
    wanted: frozenset[str],
) -> list[ImportSite]:
    sites: list[ImportSite] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        resolved = _resolve_import(repo_root, path, node)
        if resolved is None:
            continue
        if resolved == target_module:
            sites.extend(
                _direct_sites(
                    node,
                    relative_path=relative_path,
                    dotted_module=dotted_module,
                    wanted=wanted,
                ),
            )
            continue
        alias_site = _alias_site(
            node,
            resolved=resolved,
            target_module=target_module,
            leaf=leaf,
            relative_path=relative_path,
            dotted_module=dotted_module,
        )
        if alias_site is not None:
            sites.append(alias_site)
    return sites


def discriminating_markers(
    old: str,
    new: str,
    *,
    min_length: int = 16,
    max_length: int = 240,
) -> tuple[str, str] | None:
    """Return ``(old_marker, new_marker)``: the first unique stretch after the common prefix.

    Substring checking alone cannot tell variants apart when one text is a prefix of the
    other. Cutting the shared prefix gives a stretch that exists in exactly one variant,
    which is what the recording port verifies. ``None`` means the two texts are not
    reliably distinguishable — the caller must refuse the measurement instead of
    producing a verdict that compares a text with itself.
    """
    if old == new:
        return None
    common = 0
    limit = min(len(old), len(new))
    while common < limit and old[common] == new[common]:
        common += 1
    old_tail = old[common:].strip()
    new_tail = new[common:].strip()
    if len(old_tail) < min_length or len(new_tail) < min_length:
        return None
    return old_tail[:max_length], new_tail[:max_length]


class PromptOverride:
    """Swap prompt values in the defining module and every already-imported call site.

    The context manager restores exactly what it changed, so the working tree and the
    in-process modules are identical again after the block.
    """

    def __init__(
        self,
        variant: PromptVariant,
        *,
        repo_root: Path,
        target_module: str,
    ) -> None:
        self._variant = variant
        self._repo_root = repo_root
        self._target_module = target_module
        self._saved: list[tuple[ModuleType, str, object, bool]] = []
        self._expected: list[tuple[ModuleType, str, object]] = []
        self.sites: tuple[ImportSite, ...] = ()

    def _live_module(self) -> ModuleType:
        return importlib.import_module(self._target_module)

    def _remember(self, module: ModuleType, name: str) -> object | None:
        if hasattr(module, name):
            value: object = getattr(module, name)
            self._saved.append((module, name, value, True))
            return value
        self._saved.append((module, name, None, False))
        return None

    def __enter__(self) -> PromptOverride:
        """Patch the defining module and every already-imported binding of its names."""
        live = self._live_module()
        for name, value in self._variant.values.items():
            self._remember(live, name)
            setattr(live, name, value)

        names = tuple(self._variant.values)
        self.sites = discover_import_sites(self._repo_root, target_module=self._target_module, names=names)
        unsupported = [site for site in self.sites if site.kind != "direct"]
        if unsupported:
            rendered = "; ".join(site.render() for site in unsupported)
            msg = f"cannot swap {self._target_module} through unsupported import forms: {rendered}"
            raise PromptSourceError(msg)

        for site in self.sites:
            module = sys.modules.get(site.dotted_module)
            if module is None:
                if site.relative_path.startswith("src/"):
                    module = importlib.import_module(site.dotted_module)
                else:
                    # A test/script module is imported by pytest after the hook ran; it
                    # will bind the already-patched defining module at import time.
                    continue
            expected = self._variant.values[site.imported_name]
            self._remember(module, site.local_name)
            setattr(module, site.local_name, expected)
            self._expected.append((module, site.local_name, expected))
        return self

    def verify(self) -> None:
        """Raise when any patched call site no longer holds the variant value.

        Raises:
            PromptSubstitutionError: one binding was rebound (or a default argument
                captured the old object), so the run would compare text with itself.
        """
        problems: list[str] = []
        for module, name, expected in self._expected:
            actual = getattr(module, name, None)
            if actual is not expected:
                problems.append(f"{module.__name__}.{name}")
        if problems:
            msg = "prompt override did not reach: " + ", ".join(sorted(problems))
            raise PromptSubstitutionError(msg)

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        """Restore exactly the bindings this override changed (reverse order)."""
        for module, name, previous, existed in reversed(self._saved):
            if existed:
                setattr(module, name, previous)
            else:
                try:
                    delattr(module, name)
                except AttributeError:  # pragma: no cover - concurrent module edit
                    logger.warning("prompt override could not delete restored name", name=name)


@contextmanager
def overridden_prompt(
    variant: PromptVariant,
    *,
    repo_root: Path,
    target_module: str,
) -> Iterator[PromptOverride]:
    """Apply ``variant`` for the block and restore it afterwards."""
    override = PromptOverride(variant, repo_root=repo_root, target_module=target_module)
    with override:
        yield override


__all__ = [
    "ImportSite",
    "PromptOverride",
    "PromptSourceError",
    "PromptSubstitutionError",
    "PromptVariant",
    "blob_text",
    "discover_import_sites",
    "discriminating_markers",
    "find_repo_root",
    "load_module_from_source",
    "module_name_for",
    "overridden_prompt",
    "resolve_commit",
    "run_git",
    "variant_from_ref",
    "variant_from_working_tree",
]
