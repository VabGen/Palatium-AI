# tests/contract/test_scenario_runner_is_not_a_prod_path.py

"""Contract: fault injection and prompt substitution live only in the scenario runner.

``scripts/scenario_ports.py`` can break a model call on purpose (timeout, 5xx, malformed
structured output, canned answer). That is exactly the kind of switch that ends up armed
in production after a stray import, so the quarantine is a gate, not a comment:

1. no module under ``src/palatium_ai`` may import the runner or its ports;
2. the opt-in variable must not exist anywhere in the product tree or in an env template;
3. constructing ``FaultLLMPort`` outside the runner raises, even with the variable set,
   unless the caller *also* passes ``allow_injection=True``.

The positive case is included on purpose: a quarantine that cannot be opened at all would
be untested, and the next person would open it by deleting the check.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys

from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_SRC_DIR = _REPO_ROOT / "src"
_ENV_DIR = _REPO_ROOT / "env"

_RUNNER_MODULES = frozenset(
    {
        "run_scenarios",
        "scenario_checks",
        "scenario_experiments",
        "scenario_observe",
        "scenario_ports",
        "scenario_report",
        "scenario_schema",
        "scenario_stack",
    },
)
_FAULTS_ENV = "PALATIUM_SCENARIO_FAULTS"
_EXPERIMENTS_ENV = "PALATIUM_SCENARIO_EXPERIMENTS"


def _load_script(name: str) -> ModuleType:
    """Import ``scripts/<name>.py`` by path (scripts is not an importable package).

    The module must be registered in ``sys.modules`` *before* execution: dataclasses
    resolve ``cls.__module__`` there, and a module that exists only inside this frame
    makes every ``@dataclass`` on the imported file raise. Cached so repeated calls do
    not re-execute the file under the same name.
    """
    module_name = f"scenario_contract_{name}"
    cached = sys.modules.get(module_name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(module_name, _SCRIPTS_DIR / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    scripts_dir = str(_SCRIPTS_DIR)
    added = scripts_dir not in sys.path
    if added:
        # ``scenario_stack`` imports its sibling ports by plain name, like the CLI does.
        sys.path.insert(0, scripts_dir)
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    finally:
        if added:
            sys.path.remove(scripts_dir)
    return module


def _imported_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def test_no_product_module_imports_the_runner_or_its_ports() -> None:
    """The product tree cannot reach the runner: one direction of the quarantine."""
    offenders: list[str] = []
    for path in sorted(_SRC_DIR.rglob("*.py")):
        leaked = _imported_names(path) & _RUNNER_MODULES
        if leaked:
            offenders.append(f"{path.relative_to(_REPO_ROOT)}: {sorted(leaked)}")
    assert offenders == [], "product modules must not import the scenario runner:\n" + "\n".join(offenders)


def test_the_fault_switch_is_absent_from_the_product_tree_and_env_templates() -> None:
    """A variable that arms fault injection must not be documented as a product knob."""
    product_hits = [
        str(path.relative_to(_REPO_ROOT)) for path in _SRC_DIR.rglob("*.py") if _FAULTS_ENV in path.read_text(encoding="utf-8")
    ]
    assert product_hits == [], f"{_FAULTS_ENV} must not be read by the product tree: {product_hits}"

    template_hits = [
        str(path.relative_to(_REPO_ROOT))
        for path in sorted(_ENV_DIR.iterdir())
        if path.is_file() and _FAULTS_ENV in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert template_hits == [], f"{_FAULTS_ENV} must not be offered by an env template: {template_hits}"


def test_the_prompt_substitution_switch_is_absent_from_product_and_templates() -> None:
    """A variable that swaps a live turn's input must not be a product knob either."""
    product_hits = [
        str(path.relative_to(_REPO_ROOT))
        for path in _SRC_DIR.rglob("*.py")
        if _EXPERIMENTS_ENV in path.read_text(encoding="utf-8")
    ]
    assert product_hits == [], f"{_EXPERIMENTS_ENV} must not be read by the product tree: {product_hits}"

    template_hits = [
        str(path.relative_to(_REPO_ROOT))
        for path in sorted(_ENV_DIR.iterdir())
        if path.is_file() and _EXPERIMENTS_ENV in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert template_hits == [], f"{_EXPERIMENTS_ENV} must not be offered by an env template: {template_hits}"


def test_fault_port_refuses_to_build_without_the_runner_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """No env, no flag → refused (the default state of every production process)."""
    monkeypatch.delenv(_FAULTS_ENV, raising=False)
    ports = _load_script("scenario_ports")
    inner = _StubPort()
    with pytest.raises(ports.FaultInjectionRefusedError):
        ports.FaultLLMPort(inner, (ports.FaultRule(role="intent_classifier", kind="timeout"),), role="intent_classifier")


def test_fault_port_refuses_even_with_the_env_when_the_flag_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The env variable alone is not enough: the caller must ask for injection explicitly."""
    monkeypatch.setenv(_FAULTS_ENV, "1")
    ports = _load_script("scenario_ports")
    with pytest.raises(ports.FaultInjectionRefusedError):
        ports.FaultLLMPort(
            _StubPort(),
            (ports.FaultRule(role="intent_classifier", kind="timeout"),),
            role="intent_classifier",
            allow_injection=False,
        )


@pytest.mark.asyncio()
async def test_fault_port_arms_only_with_both_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both switches → the fault fires; this is the path the runner uses."""
    monkeypatch.setenv(_FAULTS_ENV, "1")
    ports = _load_script("scenario_ports")
    port = ports.FaultLLMPort(
        _StubPort(),
        (ports.FaultRule(role="intent_classifier", kind="timeout"),),
        role="intent_classifier",
        allow_injection=True,
    )
    with pytest.raises(TimeoutError):
        await port.generate([])
    # One shot: the next call reaches the wrapped port.
    completion = await port.generate([])
    assert completion.content == "{}"


@pytest.mark.asyncio()
async def test_timed_port_does_not_change_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measurement must be transparent: same content, same model, recorded once."""
    ports = _load_script("scenario_ports")
    ledger = ports.CallLedger()
    inner = _StubPort()
    port = ports.TimedLLMPort(inner, ledger, role="formatter")
    completion = await port.generate([], model="tier-small")
    assert completion is inner.completion
    assert port.resolved_model == "tier-small"
    assert ledger.summary().calls == 1
    assert ledger.summary().by_role == {"formatter": 1}


def test_env_file_loader_reads_values_like_compose(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``env/.env`` documents switches inline; the loader must strip that comment.

    Regression: a raw ``split("=")`` kept ``false   # CMD4 ...`` and ``Settings()`` died
    with ``bool_parsing`` before the first turn could run.
    """
    stack = _load_script("scenario_stack")
    env_file = tmp_path / "sample.env"
    env_file.write_text(
        "\n".join(
            (
                "K0_BARE=false     # CMD4 skill_market stays false until HITL soak",
                'K1_QUOTED="http://127.0.0.1:4000"  # loopback gateway',
                "K2_HASH_INSIDE='a#b'",
                "K3_EXPORT=1",
            ),
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("K0_BARE", raising=False)
    monkeypatch.delenv("K1_QUOTED", raising=False)
    monkeypatch.delenv("K2_HASH_INSIDE", raising=False)
    monkeypatch.delenv("K3_EXPORT", raising=False)

    loaded = stack.load_env_file(env_file)

    assert "K0_BARE" in loaded
    assert os.environ["K0_BARE"] == "false"
    assert os.environ["K1_QUOTED"] == "http://127.0.0.1:4000"
    assert os.environ["K2_HASH_INSIDE"] == "a#b"
    assert os.environ["K3_EXPORT"] == "1"


class _StubPort:
    """Minimal ``LLMPort``: one JSON answer, no network."""

    def __init__(self) -> None:
        from palatium_ai.domain.llm.models import LLMCompletion

        self.completion = LLMCompletion(content="{}", model="tier-small")

    @property
    def resolved_model(self) -> str:
        return "tier-small"

    async def generate(self, messages: object, **kwargs: object) -> object:
        _ = messages, kwargs
        return self.completion

    async def generate_stream(self, messages: object, **kwargs: object) -> object:
        _ = messages, kwargs
        yield self.completion
