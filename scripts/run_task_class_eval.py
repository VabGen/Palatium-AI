#!/usr/bin/env python3
# scripts/run_task_class_eval.py

r"""P9 C2 — measure the ``task_class`` axis BEFORE it moves a route.

Real IntentClassifier agent (same prompt, same ``json_schema`` strict wire, same tolerant
parser) over the frozen catalogue in ``agent_p9/task_class_dataset.py``. The graph is not
involved: this is an accuracy gate, not a dialog run.

    uv run python scripts/run_task_class_eval.py --split test
    uv run python scripts/run_task_class_eval.py --split all --out artifacts/agent_p9/task_class.json

Product metric: a label below ``TASK_CLASS_MIN_CONFIDENCE`` is not trusted, so the turn
takes the safe general path — such a sample is scored as ``general_task``. The owner's
inclusion gate is 0.90 on ``test``; ``--require-threshold`` makes the script exit 1 when
the effective accuracy is below it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from collections import Counter
from pathlib import Path
from uuid import uuid4

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from scenario_ports import CallLedger  # noqa: E402
from scenario_stack import ScenarioLLMFactory, configure_logging, load_env_file  # noqa: E402

from palatium_ai.application.agents.evals.agent_p9.task_class_dataset import (  # noqa: E402
    TASK_CLASS_ACCEPTANCE_ACCURACY,
    TaskClassSample,
    samples_for,
)
from palatium_ai.application.agents.harness import Harness  # noqa: E402
from palatium_ai.application.agents.intent_classifier.agent import IntentClassifierAgent  # noqa: E402
from palatium_ai.application.agents.intent_classifier.config import INTENT_CLASSIFIER_CONFIG  # noqa: E402
from palatium_ai.core.config.settings import Settings  # noqa: E402
from palatium_ai.domain.agents.intent import IntentClassifierOutput  # noqa: E402
from palatium_ai.domain.agents.messages import AgentInput, AgentOutput  # noqa: E402
from palatium_ai.domain.policies.task_class import TaskClassPolicy  # noqa: E402
from palatium_ai.domain.types.axes import TASK_CLASS_MIN_CONFIDENCE, TaskClass  # noqa: E402

_ENV_FILE = Path(__file__).resolve().parent.parent / "env" / ".env"
_ROOT = Path(__file__).resolve().parent.parent


def _prepare_settings(env_file: Path) -> Settings:
    # Same two switches the diagnosis harness uses: no cache, no live MCP. A cached
    # classification would hide a prompt regression behind an identical answer.
    import os

    os.environ.setdefault("LOG_JSON", "1")
    os.environ["RESPONSE_CACHE_ENABLED"] = "false"
    load_env_file(env_file)
    settings = Settings()
    configure_logging(settings)
    return settings


class _Prediction:
    __slots__ = ("confidence", "label", "status")

    def __init__(self, label: TaskClass, confidence: float, status: str) -> None:
        self.label = label
        self.confidence = confidence
        self.status = status


async def _predict(agent: IntentClassifierAgent, sample: TaskClassSample) -> _Prediction:
    context = {
        "continuation_kind": sample.continuation_kind or "",
        "has_prior_dialog": "true" if sample.has_prior_dialog else "false",
        "has_thread_files": "true" if sample.has_thread_files else "false",
        "attachment_count": str(sample.attachment_count),
        "attachment_kinds": "document," if sample.attachment_count else "",
        "project_agents_md": "",
    }
    output: AgentOutput = await agent.run(
        AgentInput(
            task_id=uuid4(),
            trace_id=f"task-class-{sample.sample_id}",
            instruction=sample.text,
            context=context,
        )
    )
    body = output.output
    if not isinstance(body, IntentClassifierOutput):
        return _Prediction(label="general_task", confidence=0.0, status=output.status)
    return _Prediction(label=body.task_class, confidence=body.task_class_confidence, status=output.status)


def _effective(prediction: _Prediction) -> TaskClass:
    """Product semantics: an untrusted class is ignored, not obeyed (safe general path)."""
    return TaskClassPolicy.effective(prediction.label, prediction.confidence)


def _render_matrix(rows: list[tuple[TaskClass, TaskClass]], golds: tuple[TaskClass, ...]) -> list[str]:
    by_pair = Counter(rows)
    width = max(len(g) for g in golds) + 1
    header = "gold \\ pred".ljust(width) + "".join(g[:8].rjust(9) for g in golds)
    lines = [header]
    for gold in golds:
        cells = "".join(str(by_pair.get((gold, pred), 0)).rjust(9) for pred in golds)
        lines.append(gold.ljust(width) + cells)
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--env-file", type=Path, default=_ENV_FILE)
    parser.add_argument("--out", type=Path, default=None, help="write the per-sample report as JSON")
    parser.add_argument("--require-threshold", action="store_true")
    args = parser.parse_args(argv)

    settings = _prepare_settings(args.env_file)
    ledger = CallLedger()
    harness = Harness(llm_factory=ScenarioLLMFactory(settings, ledger=ledger))
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)

    samples = tuple(
        sample
        for split in ("dev", "test")
        if args.split in (split, "all")
        for sample in samples_for(split)  # type: ignore[arg-type]
    )

    async def _run() -> list[dict[str, object]]:
        results: list[dict[str, object]] = []
        for index, sample in enumerate(samples, start=1):
            prediction = await _predict(agent, sample)
            effective = _effective(prediction)
            results.append(
                {
                    "sample_id": sample.sample_id,
                    "split": sample.split,
                    "text": sample.text,
                    "gold": sample.gold,
                    "raw_label": prediction.label,
                    "raw_confidence": round(prediction.confidence, 3),
                    "effective_label": effective,
                    "status": prediction.status,
                    "raw_hit": prediction.label == sample.gold,
                    "effective_hit": effective == sample.gold,
                }
            )
            sys.stderr.write(f"[{index}/{len(samples)}] {sample.sample_id} gold={sample.gold} pred={effective}\n")
        return results

    results = asyncio.run(_run())
    tests = [row for row in results if row["split"] == "test"]
    devs = [row for row in results if row["split"] == "dev"]

    def _accuracy(rows: list[dict[str, object]], key: str) -> float:
        return sum(1 for row in rows if row[key]) / len(rows) if rows else 0.0

    print()
    print(f"samples: {len(results)} (dev={len(devs)}, test={len(tests)})")
    if devs:
        print(f"dev : effective {_accuracy(devs, 'effective_hit'):.1%}  raw {_accuracy(devs, 'raw_hit'):.1%}  n={len(devs)}")
    if tests:
        print(f"test: effective {_accuracy(tests, 'effective_hit'):.1%}  raw {_accuracy(tests, 'raw_hit'):.1%}  n={len(tests)}")
        print()
        print("confusion matrix (effective label):")
        golds = tuple(dict.fromkeys(sample.gold for sample in samples))
        for line in _render_matrix(
            [(str(row["gold"]), str(row["effective_label"])) for row in tests],  # type: ignore[misc]
            golds,
        ):
            print(line)
        print()
        misses = [row for row in tests if not row["effective_hit"]]
        if misses:
            print("misses:")
            for row in misses:
                print(
                    f"  {row['sample_id']} gold={row['gold']} raw={row['raw_label']}"
                    f" eff={row['effective_label']} conf={row['raw_confidence']} :: {row['text']}"
                )
        else:
            print("misses: none")

    if args.out is not None:
        out = args.out if args.out.is_absolute() else _ROOT / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": "p9_task_class_eval",
            "split": args.split,
            "acceptance_accuracy": TASK_CLASS_ACCEPTANCE_ACCURACY,
            "min_confidence": TASK_CLASS_MIN_CONFIDENCE,
            "results": results,
        }
        out.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(f"wrote {out}")

    if args.require_threshold:
        accuracy = _accuracy(tests, "effective_hit")
        if accuracy < TASK_CLASS_ACCEPTANCE_ACCURACY:
            print(f"THRESHOLD FAIL: {accuracy:.1%} < {TASK_CLASS_ACCEPTANCE_ACCURACY:.0%} on test")
            return 1
        print(f"THRESHOLD PASS: {accuracy:.1%} >= {TASK_CLASS_ACCEPTANCE_ACCURACY:.0%} on test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
