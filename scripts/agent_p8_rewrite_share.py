# scripts/agent_p8_rewrite_share.py

"""Доля переписанных Contextualizer'ом ходов: до и прогноз после правила шага 1.12.

Читает сохранённые артефакты диагностики P8 (``tests/fixtures/agent_p8/*``) и считает
по каждому набору:

* **до** — ходы, где ``rewritten_query`` не совпадает с ``user_text`` (так считался G2);
* **после (прогноз)** — ходы, где правило ``SelfContainedRewritePolicy`` оставило бы
  слова пользователя дословно. Это прогноз по тем же артефактам: настоящий «после»
  появится только после подключения правила в шаге 2.

Печатается каждая пара «набор | до | после (прогноз) | сколько вернулось к словам
пользователя». Никаких выводов о качестве ответа здесь нет — только доля.

Запуск:
    uv run python scripts/agent_p8_rewrite_share.py
    uv run python scripts/agent_p8_rewrite_share.py --json docs/p8_rewrite_share.json
"""

from __future__ import annotations

import argparse
import json

from collections.abc import Iterable
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_FIXTURES = _ROOT / "tests" / "fixtures" / "agent_p8"


def _iter_turn_records(root: Path) -> Iterable[tuple[str, dict[str, Any]]]:
    """``(набор, ход)`` по всем сохранённым артефактам; повреждённый файл пропускается."""
    for path in sorted(root.rglob("*.json")):
        if path.name == "g1_token_lifecycle.json":
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        turns = payload.get("turns")
        if not isinstance(turns, list):
            continue
        dialog_id = str(payload.get("dialog_id") or path.stem)
        for turn in turns:
            if isinstance(turn, dict):
                yield dialog_id, turn


def _rewritten(turn: dict[str, Any]) -> bool:
    raw = str(turn.get("user_text") or "").strip()
    rewritten = str(turn.get("rewritten_query") or "").strip()
    return bool(rewritten) and rewritten != raw


def _kept_raw(turn: dict[str, Any]) -> bool:
    """Прогноз правила: слова пользователя остались бы дословно."""
    from palatium_ai.domain.policies.contextualizer_rewrite import RewriteAcceptancePolicy

    try:
        turn_index = int(turn.get("turn") or 1)
    except TypeError, ValueError:
        turn_index = 1
    decision = RewriteAcceptancePolicy.decide(
        raw_ask=str(turn.get("user_text") or ""),
        rewritten=str(turn.get("rewritten_query") or turn.get("user_text") or ""),
        # Prior = есть предыдущий ход в треде (индекс хода), а не «модель сказала,
        # что ссылается на прошлое»: артефакт хранит оба факта, но первый честнее.
        has_assistant_prior=turn_index > 1,
        continuation_kind=str(turn.get("continuation_kind") or "new_topic"),
    )
    return not decision.accept


def _summary(records: list[dict[str, Any]]) -> dict[str, float]:
    from palatium_ai.domain.policies.rewrite_coverage import RewriteCoveragePolicy

    total = len(records)
    if total == 0:
        return {"turns": 0, "before": 0.0, "after": 0.0, "ballooned": 0.0, "inventing": 0.0}
    before = sum(1 for turn in records if _rewritten(turn))
    after = sum(1 for turn in records if _rewritten(turn) and not _kept_raw(turn))
    ballooned = inventing = 0
    for turn in records:
        if not _rewritten(turn):
            continue
        coverage = RewriteCoveragePolicy.inspect(
            user_text=str(turn.get("user_text") or ""),
            rewritten=str(turn.get("rewritten_query") or ""),
        )
        ballooned += int(coverage.ballooned)
        inventing += int(coverage.inventing_enrichment)
    return {
        "turns": total,
        "before": before / total,
        "after": after / total,
        "ballooned": ballooned / total,
        "inventing": inventing / total,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=_DEFAULT_FIXTURES)
    parser.add_argument("--json", type=Path, default=None, help="куда записать сводку")
    args = parser.parse_args(argv)

    per_set: dict[str, list[dict[str, Any]]] = {}
    for dialog_id, turn in _iter_turn_records(args.fixtures):
        per_set.setdefault(dialog_id, []).append(turn)

    report: dict[str, dict[str, float]] = {}
    header = f"{'набор':<14} {'ходов':>6} {'до':>7} {'после*':>7} {'раздуто':>8} {'сочинено':>9}"
    print(header)
    print("-" * len(header))
    total_records: list[dict[str, Any]] = []
    for dialog_id in sorted(per_set):
        records = per_set[dialog_id]
        summary = _summary(records)
        report[dialog_id] = summary
        total_records.extend(records)
        print(
            f"{dialog_id:<14} {int(summary['turns']):>6} {summary['before']:>6.0%} "
            f"{summary['after']:>7.0%} {summary['ballooned']:>8.0%} {summary['inventing']:>9.0%}",
        )
    overall = _summary(total_records)
    report["_all"] = overall
    print("-" * len(header))
    print(
        f"{'ИТОГО':<14} {int(overall['turns']):>6} {overall['before']:>6.0%} "
        f"{overall['after']:>7.0%} {overall['ballooned']:>8.0%} {overall['inventing']:>9.0%}",
    )
    print("* после — прогноз правила на тех же артефактах; правило подключится в шаге 2.")
    print("  раздуто/сочинено — доли ходов среди переписанных (RewriteCoveragePolicy).")

    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nсводка: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
