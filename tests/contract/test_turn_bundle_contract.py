# tests/contract/test_turn_bundle_contract.py

"""SPEC-006 §5: контракт бандла хода — что в нём обязано быть и чего в нём быть не может.

Бандл — артефакт, по которому воспроизводят отказ (или «странный» ответ) без поднятого
Postgres и Langfuse. Поэтому проверяется не «файл создан», а четыре свойства, без которых
он бесполезен или опасен:

* у каждой секции есть ``available``/``reason`` — отсутствие данных видно как факт, а не
  как пустой объект (иначе «Resolution ещё не пишется в state» читается как «резолвер
  вернул пусто»);
* тело вложения и секреты не уезжают в артефакт: ``fenced_text`` считается, но не
  копируется, а реплики проходят ``redact_text`` (020);
* измеренная неполнота видна числами (``findings_total`` vs ``findings_with_evidence``),
  а не пересказом модели;
* в live-режиме ``observability`` помечается недоступной, а не заполняется нулями
  (040: метрики не восстанавливаются после хода).
"""

from __future__ import annotations

import importlib.util
import json
import sys

from types import ModuleType
from typing import TYPE_CHECKING

import pytest

from tests.support.invariants import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

_SCRIPT = REPO_ROOT / "scripts" / "turn_bundle.py"
_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "turn_bundle" / "refusal.json"
_TURN_ID = "turn-0001"


def _load_bundler() -> ModuleType:
    spec = importlib.util.spec_from_file_location("turn_bundle", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bundler = _load_bundler()


def _snapshot() -> dict[str, object]:
    return bundler.load_snapshot(_FIXTURE)


def _bundle() -> dict[str, object]:
    return bundler.bundle_from_snapshot(_snapshot())


def _section(bundle: dict[str, object], name: str) -> dict[str, object]:
    section = bundle[name]
    assert isinstance(section, dict), f"{name}: секция обязана быть объектом"
    return section


def test_every_section_declares_availability_and_source() -> None:
    bundle = _bundle()
    for name in (
        "messages",
        "turn_state",
        "resolution",
        "attachments",
        "worker",
        "verification",
        "gates",
        "answer",
        "tool_calls",
        "observability",
    ):
        section = _section(bundle, name)
        assert "available" in section, name
        assert isinstance(section["source"], str), name
        assert section["source"], name
        if not section["available"]:
            assert section.get("reason"), f"{name}: недоступность обязана называть причину"


def test_header_carries_turn_identity_and_versions() -> None:
    header = _section(_bundle(), "header")
    assert header["task_id"] == _TURN_ID
    assert header["thread_id"] == "thread-0001"
    # Версия политики и профиля — факты хода из TurnState, не константы CLI.
    assert header["policy_version"] == "1.0.0"
    assert header["facts_version"] == "facts-7"


def test_messages_are_redacted_and_reference_attachments() -> None:
    messages = _section(_bundle(), "messages")
    assert messages["available"] is True
    serialized = json.dumps(messages, ensure_ascii=False)
    assert "sk-fixture0123456789abcdef" not in serialized, "секрет из реплики не должен попадать в артефакт"
    assert "[REDACTED]" in serialized
    # Форма реплики сохраняется: иначе баг не воспроизводится.
    assert "Сравни условия оплаты" in serialized
    user_turn = [item for item in messages["messages"] if item["role"] == "user"][-1]
    assert user_turn["attachment_ids"] == ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"]
    assert user_turn["attachment_names"] == ["СФУТ 9.03-2025.pdf"]


def test_attachment_body_is_measured_but_never_copied() -> None:
    attachments = _section(_bundle(), "attachments")
    serialized = json.dumps(attachments, ensure_ascii=False)
    assert "UNTRUSTED TOOL OUTPUT fence" not in serialized, "тело файла пользователя в бандл не копируется"
    assert "fenced_text" not in serialized
    block = attachments["blocks"][0]
    assert block["fenced_chars"] > 0, "длина тела обязана быть измерена"
    assert block["text_state"] == "extracted"
    assert block["contains_pii"] is True


def test_worker_reports_measured_coverage_not_self_report() -> None:
    worker = _section(_bundle(), "worker")
    assert worker["status"] == "partial"
    assert worker["worker_kind"] == "researcher"
    assert worker["grounding_satisfied"] is False
    measured = worker["measured"]
    assert measured["available"] is True
    # Сам worker заявлял 0.4 confidence — бандл показывает измерения, а не оценку модели.
    assert measured["coverage"]["findings_total"] == 2
    assert measured["coverage"]["findings_with_evidence"] == 1


def test_verification_names_the_dropped_finding_and_the_unit() -> None:
    verification = _section(_bundle(), "verification")
    assert verification["available"] is True
    assert verification["findings_total"] == 2
    assert verification["findings_with_evidence"] == 1
    assert verification["dropped"] == 1
    assert verification["unit_kind"] == "page"
    assert verification["units_total"] == 4
    assert verification["missing"] == ["Второе условие оплаты в тексте не подтверждено дословно"]


def test_gates_state_grounding_critic_and_refusal_reason() -> None:
    gates = _section(_bundle(), "gates")
    assert gates["grounding"] == "required"
    assert gates["presentation_owner"] == "formatter"
    assert gates["thread_file_named"] is True
    assert gates["refusal_reason"] == "grounding_required_no_evidence"
    critic = gates["critic"]
    assert critic["available"] is True
    # I10: medium — это блокировка/переделка, и это видно в бандле, а не только в логе.
    assert critic["severity"] == "medium"
    assert critic["requires_review"] is True


def test_answer_text_is_the_user_facing_refusal() -> None:
    answer = _section(_bundle(), "answer")
    assert answer["available"] is True
    assert answer["locale"] == "ru-RU"
    assert answer["block_types"] == ["paragraph"]
    assert "не подтверждено дословно" in answer["text"]


def test_resolution_is_explicit_when_the_turn_did_not_record_it() -> None:
    snapshot = _snapshot()
    snapshot.pop("resolution")
    bundle = bundler.bundle_from_snapshot(snapshot)
    resolution = _section(bundle, "resolution")
    assert resolution["available"] is False
    assert "SPEC-002 §12 п.3" in resolution["reason"]
    # Резолвер при этом не притворяется «пустым результатом».
    assert "status" not in resolution


def test_resolution_payload_is_whitelisted() -> None:
    snapshot = _snapshot()
    snapshot["resolution"] = {
        "status": "resolved",
        "reason": "name_in_turn_text",
        "attachment_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "attachment_ids": ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"],
        "filename": "СФУТ 9.03-2025.pdf",
        "candidates": ["СФУТ 9.03-2025.pdf"],
        "requested_name": "",
        "internal_pointer": "must-not-leak",
    }
    resolution = _section(bundler.bundle_from_snapshot(snapshot), "resolution")
    assert resolution["status"] == "resolved"
    assert "internal_pointer" not in resolution


def test_observability_keeps_only_the_log_whitelist() -> None:
    observability = _section(_bundle(), "observability")
    assert observability["available"] is True
    assert observability["cost_usd_total"] == pytest.approx(0.0142)
    assert observability["token_by_agent"]["researcher"] == 6_200
    assert "internal_debug_field_must_not_leak" not in observability


def test_live_turn_without_hop_log_says_unavailable_instead_of_zeroes() -> None:
    state = _snapshot()["state"]
    assert isinstance(state, dict)
    bundle = bundler.build_bundle(state, turn={"task_id": _TURN_ID})
    observability = _section(bundle, "observability")
    assert observability["available"] is False
    # Ноль здесь читался бы как «ход не потратил токенов» — это была бы ложь.
    assert "cost_usd_total" not in observability
    assert "token_by_agent" not in observability


def test_absent_channels_are_listed_not_silently_skipped() -> None:
    state = _snapshot()["state"]
    assert isinstance(state, dict)
    sparse = {key: state[key] for key in ("task_id", "thread_id", "user_text")}
    bundle = bundler.build_bundle(sparse)
    absent = bundle["_absent_channels"]
    assert "execution" in absent
    assert "turn_state" in absent
    # Секции при этом остаются в артефакте: оператор видит, чего не хватает и где.
    assert _section(bundle, "worker")["available"] is False


def test_broken_channel_names_the_model_it_failed_on() -> None:
    state = _snapshot()["state"]
    assert isinstance(state, dict)
    state["execution"] = {"task_id": _TURN_ID, "status": "not-a-status"}
    with pytest.raises(bundler.BundleError, match="ResearcherTaskResult"):
        bundler.build_bundle(state)


def test_snapshot_without_state_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text(json.dumps({"turn": {"task_id": _TURN_ID}}), encoding="utf-8")
    with pytest.raises(bundler.BundleError, match="state"):
        bundler.load_snapshot(path)


def test_live_snapshot_takes_resolution_from_the_state_channel() -> None:
    """Живой бандл читает исход резолвера из канала, а не идёт в реестр второй раз.

    Канал появился в SPEC-002 §5 (Wave 19). Проверяется преобразование, а не БД: значение
    канала — типизированная модель (после serde) или ``None``, и бандл не должен угадывать.
    """
    from uuid import UUID

    from palatium_ai.domain.policies.file_reference import FileReferenceResolution

    attachment_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    resolution = FileReferenceResolution(
        status="resolved",
        attachment_id=attachment_id,
        attachment_ids=(attachment_id,),
        filename="СФУТ 9.03-2025.pdf",
        candidates=("СФУТ 9.03-2025.pdf",),
        reason="name_in_turn_text",
    )

    payload = bundler._resolution_payload(resolution)

    assert payload is not None
    section = bundler._resolution_section(payload)
    assert section["available"] is True
    assert section["attachment_id"] == str(attachment_id)
    # Нет канала — нет секции: «резолвер не вызывался» и «резолвер вернул пусто» разные факты.
    assert bundler._resolution_payload(None) is None
    assert bundler._resolution_payload("not-a-resolution") is None


def test_live_checkpoint_match_accepts_task_id_and_trace_prefix() -> None:
    values = {"task_id": "turn-0001", "trace_id": "turn-0001", "thread_id": "thread-0001"}
    assert bundler._is_target(values, turn_id="turn-0001", thread_id=None) is True
    # find_trace.py ищет по префиксу trace-id; --thread сужает общий префикс до одного треда.
    assert bundler._is_target(values, turn_id="turn-", thread_id="thread-0001") is True
    assert bundler._is_target(values, turn_id="turn-", thread_id="other-thread") is False
    assert bundler._is_target(values, turn_id="missing", thread_id=None) is False


def test_cli_writes_a_json_bundle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "bundle.json"
    code = bundler.main([_TURN_ID, "--snapshot", str(_FIXTURE), "-o", str(output)])
    assert code == 0
    written = json.loads(output.read_text(encoding="utf-8"))
    # Аргумент CLI авторитетнее снапшота: оператор просил именно этот ход.
    assert written["header"]["task_id"] == _TURN_ID
    assert written["schema_version"] == bundler.SCHEMA_VERSION
    assert "absent channels: none" in capsys.readouterr().out


def test_cli_reports_a_missing_snapshot_without_a_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = bundler.main([_TURN_ID, "--snapshot", str(tmp_path / "missing.json")])
    assert code == 2
    captured = capsys.readouterr()
    assert "turn_bundle:" in captured.err
    assert not captured.out
