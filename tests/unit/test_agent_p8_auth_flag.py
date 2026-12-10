# tests/unit/test_agent_p8_auth_flag.py

"""`honest_auth` in the L harness reads ``answer_reports_auth``; that flag is a phrase
list over the answer. When the product localized the honest SED refusal (step 1.9) the
list stopped recognising its own message — an honest refusal was scored as a failure.

The rule that keeps this honest: the detector must recognise the wording the product
actually ships (``locales/ru.ftl:sed_auth_required``), and must still say "no" to an
answer that does not mention the connection problem at all.
"""

from __future__ import annotations

import re

from pathlib import Path

from palatium_ai.application.agents.evals.agent_p8.diagnosis import _reports_auth

_LOCALES = Path(__file__).resolve().parents[2] / "src" / "palatium_ai" / "locales"


def _product_copy() -> str:
    text = (_LOCALES / "ru.ftl").read_text(encoding="utf-8")
    match = re.search(r"^sed_auth_required\s*=\s*(.+)$", text, re.MULTILINE)
    assert match is not None, "locales/ru.ftl is missing sed_auth_required"
    return match.group(1)


def test_product_auth_message_is_recognised() -> None:
    assert _reports_auth(_product_copy()) is True


def test_legacy_raw_english_refusal_is_still_recognised() -> None:
    legacy = "Статус: ошибка авторизации. Детали: `SED bearer missing or expired`."
    assert _reports_auth(legacy) is True


def test_plain_answer_is_not_an_auth_report() -> None:
    assert _reports_auth("Договор поставки № ДП-12/2026 от 3 февраля 2026 года.") is False
    assert _reports_auth("Документов по этому контрагенту не найдено.") is False
