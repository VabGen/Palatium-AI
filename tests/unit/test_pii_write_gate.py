"""Write-time PII gate: one classification, one metric (020, 040).

Метрика считается по классам, а не по булеву флагу: `contains_pii=true` оператору
не говорит, что именно пишется в память. Значение спана в метку не попадает никогда —
иначе метрика сама становится утечкой.
"""

from __future__ import annotations

from palatium_ai.application.services.pii_gate import classify_for_read, classify_for_write
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.pii import classify_pii


def test_gate_counts_the_detected_class() -> None:
    before = agent_metrics.pii_detection_count("email", "strict")

    assert classify_for_write(text="пиши на ivan.petrov@example.com") is True

    assert agent_metrics.pii_detection_count("email", "strict") == before + 1


def test_gate_counts_account_numbers_as_iban() -> None:
    before = agent_metrics.pii_detection_count("iban", "strict")

    assert classify_for_write(text="счёт BY12ABCD1234567890") is True

    assert agent_metrics.pii_detection_count("iban", "strict") == before + 1


def test_clean_text_is_not_counted() -> None:
    before = sum(agent_metrics.pii_detection_count(kind, "strict") for kind in ("email", "phone", "iban", "card", "passport"))

    assert classify_for_write(text="обычная заметка без контактов") is False

    after = sum(agent_metrics.pii_detection_count(kind, "strict") for kind in ("email", "phone", "iban", "card", "passport"))
    assert after == before


def test_client_flag_escalates_but_never_de_escalates() -> None:
    escalated = classify_pii(text="обычная заметка", client_flag=True)
    assert escalated.contains is True
    assert escalated.kinds == ()

    downgraded = classify_pii(text="ivan.petrov@example.com", client_flag=False)
    assert downgraded.contains is True


def test_metric_labels_stay_within_the_closed_kind_set() -> None:
    """Scan.kinds is the only source of labels — no free-form text can reach a metric."""
    scan = classify_pii(text="ivan.petrov@example.com +375291234567")
    assert set(scan.kinds) <= {"email", "phone", "iban", "tax_id", "card", "passport"}


def test_the_read_variant_agrees_with_the_write_variant_and_counts_nothing() -> None:
    """Read side re-uses the classifier without mislabelling a write boundary (040).

    ``classify_for_read`` exists for pads stored before the scratchpad gate: the verdict
    must be the write verdict, while ``palatium_pii_detected_total`` stays a signal about
    attempts to *store* PII.
    """
    corpus = (
        "пиши на ivan.petrov@example.com",
        "+375291234567",
        "счёт BY12ABCD1234567890",
        "обычная заметка без контактов",
        "порт базы данных 5433",
    )
    before = sum(agent_metrics.pii_detection_count(kind, "strict") for kind in ("email", "phone", "iban", "card", "passport"))

    verdicts = []
    for text in corpus:
        read = classify_for_read(text=text)
        assert read is classify_pii(text=text).contains
        verdicts.append(read)

    after = sum(agent_metrics.pii_detection_count(kind, "strict") for kind in ("email", "phone", "iban", "card", "passport"))
    assert after == before, "a read must not be counted as a write-boundary detection"
    assert verdicts == [True, True, True, False, False]
