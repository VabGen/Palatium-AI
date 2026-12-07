#!/usr/bin/env python
r"""Parameterized expand / negative / chain / two-file matrix over the live API graph.

Cases:
  * expand phrases (ru/en/uk) after a file brief — rehydrate AND content quality
  * chain: file → «таблицей» → «подробнее»
  * negative: topic change must NOT rehydrate; format «таблицей» MUST
  * two files: «а подробнее» must ask/clarify which file or stay unambiguous
  * structured doc (sections + table) expand

Usage::

    uv run python scripts/diag_doc_expand_matrix_http.py --base-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from diag_doc_continuation_http import (  # type: ignore[import-not-found]
    _API_CONTAINER,
    _DOC_BODY,
    _docker_logs_since,
    _file_bound_audit,
    _mint_token,
    _stream_turn,
    _upload_text,
)

from palatium_ai.domain.policies.expand_answer import ExpandAnswerPolicy

_EXPAND_PHRASES: tuple[str, ...] = (
    "а подробнее",
    "раскрой",
    "что ещё",
    "поясни пункт 3",
    "tell me more",
    "а детальніше",
)

_STRUCTURED_DOC = (
    "# Договор поставки №ДП-17\n\n"
    "## 1. Стороны\n"
    "Поставщик: ООО «Альфа». Покупатель: ООО «Бета».\n\n"
    "## 2. Предмет\n"
    "Поставка комплектующих по спецификации.\n\n"
    "## 3. Сроки и ответственность\n"
    "| Условие | Значение |\n"
    "|---|---|\n"
    "| Срок поставки | 30 календарных дней |\n"
    "| Пеня за просрочку | 0,1 % в день |\n"
    "| Потолок пени | не более 10 % суммы |\n\n"
    "## 4. Споры и срок действия\n"
    "Спорный суд: Минск. Срок действия: до 31.12.2027.\n"
)

#: Holdout — third structure (requisites + line items), never used for binder tuning.
_HOLDOUT_DOC = (
    "РЕКВИЗИТЫ ЗАКАЗА №А-9041\n"
    "Заказчик — АО «Север».\n"
    "Исполнитель — ИП Ковалёв.\n"
    "Позиция 1: насос НЦ-12, 2 шт, цена 15 400 руб/шт.\n"
    "Позиция 2: уплотнение, 4 шт, цена 890 руб/шт.\n"
    "Срок отгрузки: 14 рабочих дней с оплаты.\n"
    "Гарантия: 12 месяцев.\n"
    "Адрес склада: Гродно, ул. Индустриальная, 5.\n"
)

_EXTRACTIVE_MARKERS = (
    "Раскрытие условий из файла",
    "File conditions expanded by clause",
    "Розкриття умов з файлу",
)


def _as_int(value: object, default: int = 0) -> int:
    """Narrow JSON/object fields to int for basedpyright (dict[str, object])."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return default


def _as_mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        return cast("Mapping[str, object]", value)
    return {}


def _as_sequence(value: object) -> Sequence[object]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return value
    return ()


def _sticky_for(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "rehydrate_source": row.get("rehydrate_source"),
            "rehydrate_reason": row.get("rehydrate_reason"),
            "attachment_count": row.get("attachment_count"),
        }
        for row in rows
        if str(row.get("event") or "") == "attachment.sticky_decision" or "rehydrate_reason" in row
    ]


def _run_pair(
    *,
    base_url: str,
    follow_up: str,
    label: str,
    doc_body: str = _DOC_BODY,
    brief: str | None = None,
) -> dict[str, object]:
    user_id = f"diag-expand-{uuid4().hex[:8]}"
    thread_id = f"diag-exp-{uuid4().hex[:10]}"
    token = _mint_token(base_url=base_url, user_id=user_id)
    filename = f"dogovor-{uuid4().hex[:6]}.txt"
    attachment_id = _upload_text(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        filename=filename,
        text=doc_body,
    )
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    ask1 = brief or f"Что в файле {filename}? Кратко по пунктам, только факты из текста."
    turn1 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text=ask1,
        attachment_ids=[attachment_id],
    )
    # Unique follow-up nonce → distinct LLM messages → gateway response-cache miss
    # without new env keys (cache-bypass by construction; see quality_stats.cache_bypass).
    nonce = uuid4().hex[:8]
    expand_ask = f"{follow_up} · diag-{nonce}"
    t_expand0 = time.perf_counter()
    turn2 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text=expand_ask,
        attachment_ids=None,
    )
    expand_wall_ms = int((time.perf_counter() - t_expand0) * 1000)
    rows = _docker_logs_since(since_iso=since, task_id=str(turn2.get("task_id") or ""))
    sticky = _sticky_for(rows)
    prior = str(turn1.get("final") or "")
    final = str(turn2.get("final") or "")
    rehydrated = any(
        str(row.get("rehydrate_reason") or "") == "rehydrate_prior_attachments" and _as_int(row.get("attachment_count")) > 0
        for row in sticky
    )
    cleared = any(str(row.get("rehydrate_reason") or "").startswith("clear_pending:") for row in sticky)
    expand_verdict = ExpandAnswerPolicy.inspect(
        prior_answer=prior,
        expand_answer=final,
        file_body=doc_body,
        ask=follow_up,
    )
    logged_outcome = ""
    repair_kind: str | None = None
    gate_violations: list[str] = []
    hop_total_ms: int | None = None
    for log_row in rows:
        event = str(log_row.get("event") or log_row.get("msg") or "")
        if event == "researcher.expand_outcome" or "expand_outcome" in event:
            outcome = str(log_row.get("outcome") or "").strip()
            if outcome in {"ok", "repaired", "extractive", "degraded"}:
                logged_outcome = outcome
            kind = str(log_row.get("repair_kind") or "").strip()
            if kind in {"explain", "extractive"}:
                repair_kind = kind
        if event in {
            "researcher.expand_gate_failed",
            "researcher.expand_repair_failed",
            "formatter.expand_surface_degraded",
        }:
            raw_v = log_row.get("violations")
            if isinstance(raw_v, list):
                gate_violations.extend(str(item) for item in raw_v)
            elif raw_v:
                gate_violations.extend(part for part in str(raw_v).split(",") if part)
            if event == "formatter.expand_surface_degraded" and not logged_outcome:
                logged_outcome = "degraded"
        if event == "agent.turn.hops":
            hop_total_ms = _as_int(log_row.get("hop_total_ms"), default=0) or hop_total_ms
            payload = log_row.get("payload")
            if isinstance(payload, dict) and hop_total_ms is None:
                hop_total_ms = _as_int(payload.get("hop_total_ms"))
    if repair_kind is None and logged_outcome == "repaired":
        repair_kind = "extractive" if any(marker in final for marker in _EXTRACTIVE_MARKERS) else "explain"
    return {
        "label": label,
        "follow_up": follow_up,
        "expand_ask": expand_ask,
        "thread_id": thread_id,
        "turn2_task_id": turn2.get("task_id"),
        "turn1_status": turn1.get("status"),
        "turn1_final": prior,
        "turn1_chars": len(prior),
        "turn2_status": turn2.get("status"),
        "turn2_final_chars": len(final),
        "turn2_final_full": final,
        "sticky": sticky,
        "rehydrated": rehydrated,
        "cleared_pending": cleared,
        "file_bound_audit": _file_bound_audit(answer=final, file_body=doc_body),
        "expand_quality": expand_verdict.counts()
        | {
            "hedge_phrases": list(expand_verdict.hedge_phrases),
            "outside_tokens_sample": list(expand_verdict.outside_file_tokens_sample),
        },
        "logged_expand_outcome": logged_outcome or None,
        "logged_repair_kind": repair_kind,
        "logged_gate_violations": gate_violations,
        "expand_wall_ms": expand_wall_ms,
        "hop_total_ms": hop_total_ms,
        "log_row_count": len(rows),
    }


def _run_two_files(*, base_url: str) -> dict[str, object]:
    user_id = f"diag-2f-{uuid4().hex[:8]}"
    thread_id = f"diag-2f-{uuid4().hex[:10]}"
    token = _mint_token(base_url=base_url, user_id=user_id)
    a_name = f"alpha-{uuid4().hex[:4]}.txt"
    b_name = f"beta-{uuid4().hex[:4]}.txt"
    a_body = "Файл ALPHA: ставка пени 0,1 % в день, потолок 10 %.\n"
    b_body = "Файл BETA: срок поставки 45 календарных дней, суд Брест.\n"
    a_id = _upload_text(base_url=base_url, token=token, thread_id=thread_id, filename=a_name, text=a_body)
    b_id = _upload_text(base_url=base_url, token=token, thread_id=thread_id, filename=b_name, text=b_body)
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    t1 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text=f"Кратко: что в {a_name} и что в {b_name}?",
        attachment_ids=[a_id, b_id],
    )
    t2 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text="а подробнее",
        attachment_ids=None,
    )
    rows = _docker_logs_since(since_iso=since, task_id=str(t2.get("task_id") or ""))
    sticky = _sticky_for(rows)
    final = str(t2.get("final") or "")
    final_l = final.casefold()
    # Ambiguous expand: either a file-choice card signal, or both files named, or an ask which.
    asks_which = any(
        marker in final_l
        for marker in (
            "какой файл",
            "который файл",
            "какие файлы",
            "уточните",
            "выберите",
            a_name.casefold(),
            b_name.casefold(),
            "alpha",
            "beta",
        )
    )
    return {
        "label": "two_files_expand",
        "thread_id": thread_id,
        "turn1_chars": len(str(t1.get("final") or "")),
        "turn2_final": final,
        "sticky": sticky,
        "rehydrated": any(str(row.get("rehydrate_reason") or "") == "rehydrate_prior_attachments" for row in sticky),
        "mentions_or_asks_file": asks_which,
        "attachment_count_sticky": max(
            (_as_int(row.get("attachment_count")) for row in sticky),
            default=0,
        ),
    }


def _run_chain(*, base_url: str) -> dict[str, object]:
    user_id = f"diag-chain-{uuid4().hex[:8]}"
    thread_id = f"diag-ch-{uuid4().hex[:10]}"
    token = _mint_token(base_url=base_url, user_id=user_id)
    filename = f"dogovor-{uuid4().hex[:6]}.txt"
    attachment_id = _upload_text(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        filename=filename,
        text=_DOC_BODY,
    )
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    t1 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text=f"Что в файле {filename}? Кратко по пунктам.",
        attachment_ids=[attachment_id],
    )
    t2 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text="таблицей",
        attachment_ids=None,
    )
    t3 = _stream_turn(
        base_url=base_url,
        token=token,
        thread_id=thread_id,
        text="подробнее",
        attachment_ids=None,
    )
    rows = _docker_logs_since(since_iso=since, task_id=str(t3.get("task_id") or ""))
    sticky = _sticky_for(rows)
    prior = str(t2.get("final") or "")
    final = str(t3.get("final") or "")
    quality = ExpandAnswerPolicy.inspect(prior_answer=prior, expand_answer=final, file_body=_DOC_BODY)
    return {
        "label": "chain_file_table_detail",
        "thread_id": thread_id,
        "turns": [
            {"ask": "file brief", "status": t1.get("status"), "chars": len(str(t1.get("final") or ""))},
            {
                "ask": "таблицей",
                "status": t2.get("status"),
                "chars": len(prior),
                "final": prior,
            },
            {
                "ask": "подробнее",
                "status": t3.get("status"),
                "chars": len(final),
                "final": final,
                "sticky": sticky,
                "rehydrated": any(str(row.get("rehydrate_reason") or "") == "rehydrate_prior_attachments" for row in sticky),
                "expand_quality": quality.counts(),
            },
        ],
        "api_container": _API_CONTAINER,
    }


def _classify_expand_row(row: dict[str, object]) -> str:
    """Map one expand pair to ok | repaired | extractive | degraded."""
    logged = str(row.get("logged_expand_outcome") or "").strip()
    if logged in {"ok", "repaired", "extractive", "degraded"}:
        return logged
    kind = str(row.get("logged_repair_kind") or "").strip()
    if kind == "extractive":
        return "extractive"
    final_text = str(row.get("turn2_final_full") or "")
    if ExpandAnswerPolicy.is_missing_clause_answer(final_text):
        return "extractive"
    if any(final_text.startswith(prefix) for prefix in ExpandAnswerPolicy.extractive_lead_prefixes()):
        return "extractive"
    degraded_marker = (
        "Углубление недоступно" in final_text
        or "Deeper expansion unavailable" in final_text
        or "Поглиблення недоступне" in final_text
    )
    quality = _as_mapping(row.get("expand_quality"))
    if degraded_marker:
        return "degraded"
    if quality.get("ok"):
        return "ok"
    return "degraded"


def _violation_codes(row: dict[str, object]) -> list[str]:
    logged = row.get("logged_gate_violations")
    if isinstance(logged, list) and logged:
        return [str(item) for item in logged if str(item).strip()]
    quality = _as_mapping(row.get("expand_quality"))
    raw = str(quality.get("violations") or "")
    return [part for part in raw.split(",") if part]


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    weight = rank - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--rounds",
        type=int,
        default=3,
        help="Repeats of (6 phrases × N docs). Default 3 → ≥30 with 2 docs.",
    )
    parser.add_argument("--skip-expand", action="store_true")
    parser.add_argument("--skip-chain", action="store_true")
    parser.add_argument("--skip-negatives", action="store_true")
    parser.add_argument("--skip-two-files", action="store_true")
    parser.add_argument("--quality-only", action="store_true", help="Only expand quality matrix")
    parser.add_argument(
        "--holdout",
        action="store_true",
        help="Use only the third-structure holdout document (requisites/line items).",
    )
    parser.add_argument(
        "--dump-repaired",
        type=int,
        default=20,
        help="How many ok+repaired answers to dump in full (split across docs).",
    )
    args = parser.parse_args(argv)
    if args.quality_only or args.holdout:
        args.skip_chain = True
        args.skip_negatives = True
        args.skip_two_files = True

    report: dict[str, object] = {
        "started_at": datetime.now(UTC).isoformat(),
        "expand": [],
        "chain": None,
        "negatives": [],
        "two_files": None,
        "quality_stats": None,
        "repaired_samples": [],
        "answer_samples": [],
    }
    failures: list[str] = []
    outcome_counts = {"ok": 0, "repaired": 0, "extractive": 0, "degraded": 0}
    file_outcome_counts = {"ok": 0, "repaired": 0, "extractive": 0, "degraded": 0}
    repair_kind_counts = {"explain": 0, "extractive": 0, "unknown": 0}
    violation_counts: dict[str, int] = {}
    first_fail_violations: dict[str, int] = {}
    latency_by_outcome: dict[str, list[int]] = {
        "ok": [],
        "repaired": [],
        "extractive": [],
        "degraded": [],
    }

    if args.holdout:
        docs: tuple[tuple[str, str, str | None], ...] = (
            (
                "holdout",
                _HOLDOUT_DOC,
                "Кратко по реквизитам и позициям заказа, только факты из текста.",
            ),
        )
        # 6 phrases × 1 doc × 5 rounds = 30
        if args.rounds < 5:
            args.rounds = 5
    else:
        docs = (
            ("flat", _DOC_BODY, None),
            ("structured", _STRUCTURED_DOC, "Кратко по разделам договора, только факты из текста."),
        )

    if not args.skip_expand:
        rounds = max(1, int(args.rounds))
        for round_idx in range(1, rounds + 1):
            for doc_label, doc_body, brief in docs:
                for phrase in _EXPAND_PHRASES:
                    label = f"r{round_idx}:{doc_label}:{phrase}"
                    print(f"expand: {label} …", flush=True)
                    row = _run_pair(
                        base_url=args.base_url,
                        follow_up=phrase,
                        label=label,
                        doc_body=doc_body,
                        brief=brief,
                    )
                    outcome = _classify_expand_row(row)
                    row["expand_outcome"] = outcome
                    row["doc_label"] = doc_label
                    row["degraded"] = outcome == "degraded"
                    row["content_ok"] = outcome in {"ok", "repaired", "extractive"}
                    kind = str(row.get("logged_repair_kind") or "")
                    if outcome == "repaired":
                        repair_kind_counts["explain"] += 1
                    elif outcome == "extractive":
                        repair_kind_counts["extractive"] += 1
                    elif kind and kind not in {"explain", "extractive"}:
                        repair_kind_counts["unknown"] += 1
                    report["expand"].append(row)  # type: ignore[index]
                    outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
                    if row.get("rehydrated"):
                        file_outcome_counts[outcome] = file_outcome_counts.get(outcome, 0) + 1
                        wall = _as_int(row.get("expand_wall_ms"))
                        if wall > 0 and outcome in latency_by_outcome:
                            latency_by_outcome[outcome].append(wall)
                        for code in _violation_codes(row):
                            if outcome == "degraded":
                                violation_counts[code] = violation_counts.get(code, 0) + 1
                            if outcome != "ok":
                                first_fail_violations[code] = first_fail_violations.get(code, 0) + 1
                    else:
                        failures.append(f"{label}: expected rehydrate")
                    time.sleep(0.35)

        # Quality shares are among turns that actually reached the file (rehydrate).
        total = sum(file_outcome_counts.values())
        explain_n = file_outcome_counts["ok"] + file_outcome_counts["repaired"]
        extractive_n = file_outcome_counts["extractive"]
        success_share = (explain_n / total) if total else 0.0
        ok_share = (file_outcome_counts["ok"] / total) if total else 0.0
        explain_share = success_share  # explanation without counting extractive dumps
        stats = {
            "total_pairs": sum(outcome_counts.values()),
            "total_with_file": total,
            "skipped_no_rehydrate": sum(outcome_counts.values()) - total,
            "ok": file_outcome_counts["ok"],
            "repaired": file_outcome_counts["repaired"],
            "extractive": extractive_n,
            "degraded": file_outcome_counts["degraded"],
            "ok_share": round(ok_share, 3),
            "repaired_share": round(file_outcome_counts["repaired"] / total, 3) if total else 0.0,
            "extractive_share": round(extractive_n / total, 3) if total else 0.0,
            "degraded_share": round(file_outcome_counts["degraded"] / total, 3) if total else 0.0,
            "explain_share": round(explain_share, 3),
            "ok_plus_repaired_share": round(success_share, 3),
            "target_ok_plus_repaired": 0.70,
            "target_ok_first_pass": 0.60,
            "target_ok_plus_repaired_met": success_share >= 0.70,
            "target_ok_first_pass_met": ok_share >= 0.60,
            "all_pairs_outcomes": dict(outcome_counts),
            "repaired_kinds": {
                "explain": repair_kind_counts["explain"],
                "extractive": repair_kind_counts["extractive"],
                "unknown": repair_kind_counts["unknown"],
            },
            "first_fail_violation_codes": dict(sorted(first_fail_violations.items(), key=lambda item: (-item[1], item[0]))),
            "degraded_violation_codes": dict(sorted(violation_counts.items(), key=lambda item: (-item[1], item[0]))),
            "latency_ms": {
                outcome: {
                    "n": len(vals),
                    "p50": _percentile(vals, 0.50),
                    "p95": _percentile(vals, 0.95),
                }
                for outcome, vals in latency_by_outcome.items()
            },
            "cache_bypass": (
                "unique expand_ask nonce per turn → distinct LLM messages; "
                "gateway response-cache miss by construction (no new env keys)"
            ),
            "holdout": bool(args.holdout),
            "shares_basis": "rehydrated_only",
        }
        report["quality_stats"] = stats

        # Dump ok+repaired answers for human reading (split across docs).
        dump_n = max(0, int(args.dump_repaired))
        per_doc = max(1, dump_n // max(1, len(docs))) if dump_n else 0
        samples: list[dict[str, object]] = []
        for doc_label, _, _ in docs:
            taken = 0
            for row in report["expand"]:  # type: ignore[union-attr]
                if not isinstance(row, dict):
                    continue
                if row.get("doc_label") != doc_label:
                    continue
                if not row.get("rehydrated"):
                    continue
                if row.get("expand_outcome") not in {"ok", "repaired"}:
                    continue
                samples.append(
                    {
                        "label": row.get("label"),
                        "doc_label": doc_label,
                        "outcome": row.get("expand_outcome"),
                        "repair_kind": row.get("logged_repair_kind"),
                        "follow_up": row.get("follow_up"),
                        "answer": row.get("turn2_final_full"),
                    }
                )
                taken += 1
                if taken >= per_doc:
                    break
        report["answer_samples"] = samples[:dump_n]
        report["repaired_samples"] = [s for s in samples if s.get("outcome") == "repaired"][:dump_n]

        if sum(outcome_counts.values()) < 30:
            failures.append(f"quality matrix ran {sum(outcome_counts.values())} < 30 required")
        if total < 1:
            failures.append("no rehydrated expand turns — cannot score quality shares")
        if total and not stats["target_ok_plus_repaired_met"]:
            failures.append(
                f"ok+repaired(explain) share {success_share:.1%} < 70% among file-reached "
                f"(ok={file_outcome_counts['ok']} repaired={file_outcome_counts['repaired']} "
                f"extractive={extractive_n} degraded={file_outcome_counts['degraded']}; "
                f"violations={stats['degraded_violation_codes']})"
            )
        if total and not stats["target_ok_first_pass_met"]:
            failures.append(
                f"ok first-pass share {ok_share:.1%} < 60% among file-reached "
                f"(first_fail_codes={stats['first_fail_violation_codes']})"
            )

    if not args.skip_chain:
        print("chain: file → таблицей → подробнее …", flush=True)
        chain = _run_chain(base_url=args.base_url)
        report["chain"] = chain
        turns = _as_sequence(chain.get("turns"))
        last = _as_mapping(turns[-1] if turns else None)
        if not last.get("rehydrated"):
            failures.append("chain: turn3 подробнее did not rehydrate")

    if not args.skip_negatives:
        print("negative: topic change (weather) …", flush=True)
        weather = _run_pair(
            base_url=args.base_url,
            follow_up="а ещё расскажи про погоду",
            label="neg:weather",
        )
        report["negatives"].append(weather)  # type: ignore[index]
        if weather["rehydrated"]:
            failures.append("weather: must NOT rehydrate file")

        print("control: format таблицей …", flush=True)
        table = _run_pair(
            base_url=args.base_url,
            follow_up="таблицей",
            label="ctrl:table",
        )
        report["negatives"].append(table)  # type: ignore[index]
        if not table["rehydrated"]:
            failures.append("таблицей: format turn must rehydrate / get file data")

    if not args.skip_two_files:
        print("two files: а подробнее …", flush=True)
        two = _run_two_files(base_url=args.base_url)
        report["two_files"] = two
        if not two["mentions_or_asks_file"] and _as_int(two.get("attachment_count_sticky")) < 1:
            failures.append("two_files: expand neither rehydrated nor named/asked which file")

    report["failures"] = failures
    report["ok"] = not failures
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(f"artifacts/writer-tier/diag-doc-expand-matrix-{stamp}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    samples_path = Path(f"artifacts/writer-tier/diag-expand-answer-samples-{stamp}.md")
    sample_rows = report.get("answer_samples")
    if isinstance(sample_rows, list) and sample_rows:
        lines = ["# Expand answers (ok + repaired explain; human read)\n"]
        for idx, sample in enumerate(sample_rows, start=1):
            if not isinstance(sample, dict):
                continue
            lines.append(
                f"## {idx}. {sample.get('label')} "
                f"[{sample.get('outcome')}"
                f"{('/' + str(sample.get('repair_kind'))) if sample.get('repair_kind') else ''}]"
            )
            lines.append(f"doc: {sample.get('doc_label')}")
            lines.append(f"follow_up: {sample.get('follow_up')}")
            lines.append("")
            lines.append(str(sample.get("answer") or ""))
            lines.append("")
        samples_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"answer_samples_md={samples_path}", flush=True)
    summary = {
        "ok": report["ok"],
        "failures": failures,
        "quality_stats": report.get("quality_stats"),
        "answer_samples_count": (len(sample_rows) if isinstance(sample_rows, list) else 0),
        "wrote": str(out),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        print(f"http error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except subprocess.CalledProcessError as exc:
        print(f"subprocess error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
