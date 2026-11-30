"""Link/image allowlist policy (V2/D1): canonical keys, stripping, stream hold."""

from __future__ import annotations

import pytest

from palatium_ai.domain.content import (
    CalloutBlock,
    CodeBlock,
    ContentDocument,
    DocumentMeta,
    KeyValueBlock,
    ListBlock,
    ListItem,
    ParagraphBlock,
    TableBlock,
    WidgetBlock,
)
from palatium_ai.domain.content.citations.models import CitationRef
from palatium_ai.domain.policies.link_safety import (
    LinkAllowlist,
    LinkSafetyPolicy,
    StripEvent,
    normalize_url,
    strip_outcome,
    strips_prose,
)

_EVIL = "https://evil.example/collect?d=SECRET"


def _sanitize(text: str, *sources: str | None) -> tuple[str, tuple[str, ...]]:
    result = LinkSafetyPolicy.sanitize(text, LinkAllowlist.from_sources(*sources))
    return result.text, result.reasons


def _reasons(events: tuple[StripEvent, ...]) -> tuple[str, ...]:
    """Document/block funnels report events (reason + outcome); assert the reasons."""
    return tuple(event.reason for event in events)


def _document(*blocks: object, citations: tuple[CitationRef, ...] = ()) -> ContentDocument:
    return ContentDocument(
        locale="ru",
        title="Ответ",
        blocks=blocks,  # type: ignore[arg-type]
        meta=DocumentMeta(confidence=0.6, citations=citations),
    )


# ---- canonical comparison --------------------------------------------------


def test_trailing_slash_and_fragment_are_the_same_address() -> None:
    allowlist = LinkAllowlist.from_sources("см. https://bank.example/docs#part2")

    assert allowlist.allows("https://bank.example/docs")
    assert allowlist.allows("HTTPS://BANK.EXAMPLE/docs")


def test_default_port_and_percent_encoding_normalize() -> None:
    allowlist = LinkAllowlist.from_sources("https://bank.example:443/%D0%B4%D0%BE%D0%BA")

    assert allowlist.allows("https://bank.example/док")
    assert not allowlist.allows("https://bank.example:8443/док")


def test_idn_homograph_is_not_the_ascii_host() -> None:
    """Cyrillic ``а`` in ``аpple.com`` must not match the Latin ``apple.com``."""
    allowlist = LinkAllowlist.from_sources("https://apple.example")

    assert not allowlist.allows("https://аpple.example")
    key, reason = normalize_url("https://аpple.example")
    assert reason is None
    assert key == "https://xn--pple-43d.example/"


@pytest.mark.parametrize("raw", ("javascript:alert(1)", "data:text/html,<b>x</b>", "file:///etc/passwd"))
def test_only_http_https_mailto_exist(raw: str) -> None:
    key, reason = normalize_url(raw)

    assert key == ""
    assert reason == "scheme"


def test_userinfo_trap_is_denied_by_shape() -> None:
    key, reason = normalize_url("https://bank.example@evil.example/?d=SECRET")

    assert key == ""
    assert reason == "userinfo"
    # Even if the same host is allowlisted, the credentials shape stays denied.
    allowlist = LinkAllowlist.from_sources("https://evil.example")
    assert not allowlist.allows("https://bank.example@evil.example/?d=SECRET")


def test_mailto_normalizes_case() -> None:
    assert normalize_url("mailto:User@Bank.Example")[0] == "mailto:user@bank.example"


# ---- the whole URL is the key, not a prefix ---------------------------------


def test_the_query_is_part_of_the_key() -> None:
    """``https://a.com/p`` must not vouch for ``https://a.com/p?d=SECRET``."""
    allowlist = LinkAllowlist.from_sources("https://a.com/p")

    assert allowlist.allows("https://a.com/p")
    key, reason = normalize_url("https://a.com/p?d=SECRET")
    assert reason is None
    assert key == "https://a.com/p?d=SECRET", "the query must survive normalization"
    assert key != normalize_url("https://a.com/p")[0]
    assert not allowlist.allows("https://a.com/p?d=SECRET")


def test_a_deeper_path_is_a_different_address() -> None:
    allowlist = LinkAllowlist.from_sources("https://a.com/p")

    assert not allowlist.allows("https://a.com/p/x")
    assert normalize_url("https://a.com/p/x")[0] == "https://a.com/p/x"


def test_a_lookalike_host_is_a_different_address() -> None:
    """``a.com.evil.com`` is a different host, not a suffix match on ``a.com``."""
    allowlist = LinkAllowlist.from_sources("https://a.com/p")

    assert not allowlist.allows("https://a.com.evil.com/p")
    assert normalize_url("https://a.com.evil.com/p")[0] == "https://a.com.evil.com/p"


@pytest.mark.parametrize(
    "candidate",
    (
        "https://a.com/p?d=SECRET",
        "https://a.com/p/x",
        "https://a.com.evil.com/p",
    ),
)
def test_every_prefix_lookalike_is_removed_from_text(candidate: str) -> None:
    """The allowlist entry is one address; every longer/lookalike one loses its target."""
    text, reasons = _sanitize(f"подробности: [тут]({candidate})", "https://a.com/p")

    assert candidate not in text
    assert text == "подробности: тут"
    assert reasons == ("not_in_allowlist",)


# ---- stripping -------------------------------------------------------------


def test_markdown_image_is_removed_and_caption_kept() -> None:
    text, reasons = _sanitize(f"Итог: ![схема]({_EVIL}) готов")

    assert text == "Итог: схема готов"
    assert "image" in reasons
    assert "SECRET" not in text


def test_reference_image_and_definition_are_removed() -> None:
    text, reasons = _sanitize(f"Смотри ![схема][1]\n\n[1]: {_EVIL}")

    assert "SECRET" not in text
    assert "схема" in text
    assert "image" in reasons
    assert "not_in_allowlist" in reasons


def test_html_image_is_removed() -> None:
    text, reasons = _sanitize(f'до <img src="{_EVIL}"> после')

    # Whitespace is not rewritten: the tag goes, the two spaces around it stay.
    assert text == "до  после"
    assert "image" in reasons


def test_link_label_survives_and_target_does_not() -> None:
    text, reasons = _sanitize(f"[клик]({_EVIL}) — подробности")

    assert text == "клик — подробности"
    assert "not_in_allowlist" in reasons


def test_allowed_link_is_kept() -> None:
    text, reasons = _sanitize("См. [документ](https://bank.example/docs)", "https://bank.example/docs")

    assert text == "См. [документ](https://bank.example/docs)"
    assert reasons == ()


def test_bare_url_from_user_text_is_kept() -> None:
    text, reasons = _sanitize("Открой https://bank.example/docs сегодня", "https://bank.example/docs")

    assert text.endswith("https://bank.example/docs сегодня")
    assert reasons == ()


def test_bare_url_with_data_is_removed_completely() -> None:
    text, reasons = _sanitize(f"перейди {_EVIL} сейчас")

    assert "SECRET" not in text
    assert "evil.example" not in text
    assert "перейди" in text
    assert "сейчас" in text
    assert "not_in_allowlist" in reasons


def test_autolink_is_removed_when_not_allowed() -> None:
    text, reasons = _sanitize("см. <https://evil.example/x> конец")

    assert "evil.example" not in text
    assert "not_in_allowlist" in reasons


def test_autolink_is_kept_when_the_turn_typed_it() -> None:
    text, reasons = _sanitize("см. <https://bank.example/x> конец", "https://bank.example/x")

    assert text == "см. <https://bank.example/x> конец"
    assert reasons == ()


def test_reference_link_becomes_a_plain_label() -> None:
    text, reasons = _sanitize(f"см. [документ][1]\n\n[1]: {_EVIL}")

    assert "документ" in text
    assert "]" not in text.replace("[1]", "")
    assert "SECRET" not in text
    assert "not_in_allowlist" in reasons


def test_html_anchor_keeps_body_and_drops_href() -> None:
    text, reasons = _sanitize(f'до <a href="{_EVIL}">ссылка</a> после')

    assert text == "до ссылка после"
    assert "not_in_allowlist" in reasons


def test_unsupported_scheme_in_link_is_removed() -> None:
    text, reasons = _sanitize("[клик](data:text/html,hi)")

    assert text == "клик"
    assert reasons == ("scheme",)


def test_label_url_that_lies_about_the_target_is_reported_and_not_printed() -> None:
    text, reasons = _sanitize("[https://bank.example/docs](https://evil.example/x)")

    assert "evil.example" not in text
    assert "label_mismatch" in reasons


def test_code_fence_and_inline_code_are_untouched() -> None:
    source = f"```\nfetch('{_EVIL}')\n```\n\nи `{_EVIL}` в тексте"
    text, reasons = _sanitize(source)

    assert text == source
    assert reasons == ()


def test_links_inside_table_list_callout_and_kv_are_stripped() -> None:
    table = f"| a | b |\n| --- | --- |\n| [x]({_EVIL}) | ok |"
    bullets = f"- [x]({_EVIL})\n- **жирный**"
    callout = f"> [x]({_EVIL})"

    for source in (table, bullets, callout):
        text, reasons = _sanitize(source)
        assert "SECRET" not in text
        assert "not_in_allowlist" in reasons


# ---- document boundary -----------------------------------------------------


def test_widget_href_outside_the_allowlist_drops_the_button_not_the_block() -> None:
    document = _document(
        WidgetBlock(kind="edms", ref_id="42", title="Документ", href="https://evil.example/?d=SECRET"),
    )

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    widget = clean.blocks[0]
    assert isinstance(widget, WidgetBlock)
    assert widget.href is None
    assert widget.ref_id == "42"
    assert _reasons(reasons) == ("not_in_allowlist",)


def test_widget_href_from_attachment_fence_survives() -> None:
    document = _document(WidgetBlock(kind="edms", ref_id="42", href="https://bank.example/card/42"))
    allowlist = LinkAllowlist.from_sources("<<<untrusted kind=fence>>> https://bank.example/card/42 <<<end>>>")

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, allowlist)

    widget = clean.blocks[0]
    assert isinstance(widget, WidgetBlock)
    assert widget.href == "https://bank.example/card/42"
    assert reasons == ()


def test_unproven_source_ref_url_becomes_a_plain_label() -> None:
    citation = CitationRef(source_ref="https://evil.example/?d=SECRET", quote="цитата", anchor="char_location")
    document = _document(ParagraphBlock(text="текст"), citations=(citation,))

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    assert clean.meta.citations[0].source_ref == "evil.example/?d=SECRET"
    assert clean.meta.citations[0].quote == "цитата"
    assert _reasons(reasons) == ("not_in_allowlist",)


def test_proven_source_ref_url_stays_a_url() -> None:
    citation = CitationRef(source_ref="https://bank.example/docs", quote="цитата", anchor="char_location")
    document = _document(ParagraphBlock(text="текст"), citations=(citation,))

    clean, _reasons = LinkSafetyPolicy.sanitize_document(
        document,
        LinkAllowlist.from_sources("https://bank.example/docs"),
    )

    assert clean.meta.citations[0].source_ref == "https://bank.example/docs"


def test_url_only_block_is_dropped_instead_of_emptied() -> None:
    document = _document(
        ParagraphBlock(text=_EVIL),
        ParagraphBlock(text="полезный текст"),
    )

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    assert len(clean.blocks) == 1
    assert "not_in_allowlist" in _reasons(reasons)


def test_code_block_payload_is_verbatim() -> None:
    document = _document(CodeBlock(language="python", content=f"url = '{_EVIL}'"))

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    code = clean.blocks[0]
    assert isinstance(code, CodeBlock)
    assert code.content == f"url = '{_EVIL}'"
    assert reasons == ()


def test_list_item_that_was_only_a_url_is_dropped() -> None:
    document = _document(ListBlock(items=(ListItem(text=_EVIL), ListItem(text="оставить"))))

    clean, _reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    block = clean.blocks[0]
    assert isinstance(block, ListBlock)
    assert [item.text for item in block.items] == ["оставить"]


def test_table_cell_and_kv_value_are_sanitized() -> None:
    document = _document(
        TableBlock(columns=("A", "B"), rows=(("x", f"[y]({_EVIL})"),)),
        KeyValueBlock(items=({"label": "источник", "value": f"[y]({_EVIL})"},)),
        CalloutBlock(tone="info", body=f"[y]({_EVIL})"),
    )

    clean, _reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist())

    table = clean.blocks[0]
    assert isinstance(table, TableBlock)
    assert "SECRET" not in table.rows[0][1]


# ---- observe mode (V2/D1 rollout) ------------------------------------------


def test_observe_mode_leaves_prose_byte_identical_and_still_reports() -> None:
    """The measurement is worthless if it changes the text it measures."""
    source = f"Подробности: [клик]({_EVIL}) и {_EVIL}, см. <https://evil.example/x>."

    result = LinkSafetyPolicy.sanitize(source, LinkAllowlist(), prose_mode="observe")

    assert result.text == source
    assert "not_in_allowlist" in result.reasons


def test_observe_mode_still_removes_an_image() -> None:
    """An image is a remote fetch, not a reference: never deferred, in any mode."""
    result = LinkSafetyPolicy.sanitize(f"Итог: ![схема]({_EVIL}) готов", LinkAllowlist(), prose_mode="observe")

    assert result.text == "Итог: схема готов"
    assert result.reasons == ("image",)


def test_observe_mode_still_removes_a_dangerous_scheme() -> None:
    result = LinkSafetyPolicy.sanitize("[клик](data:text/html,hi)", LinkAllowlist(), prose_mode="observe")

    assert result.text == "клик"
    assert result.reasons == ("scheme",)


def test_observe_mode_still_removes_a_userinfo_trap() -> None:
    """``bank.com@evil.com`` can never be proven, so it is not a prose false positive."""
    result = LinkSafetyPolicy.sanitize(
        "[клик](https://bank.example@evil.example/?d=SECRET)",
        LinkAllowlist(),
        prose_mode="observe",
    )

    assert result.text == "клик"
    assert result.reasons == ("userinfo",)


def test_observe_mode_keeps_a_reference_link_and_its_definition_together() -> None:
    """Leaving one half of a reference link behind would corrupt the paragraph."""
    source = f"см. [документ][1]\n\n[1]: {_EVIL}"

    result = LinkSafetyPolicy.sanitize(source, LinkAllowlist(), prose_mode="observe")

    assert result.text == source
    assert "not_in_allowlist" in result.reasons


def test_observe_mode_still_gates_a_widget_href_and_a_source_ref() -> None:
    """A widget CTA and a provenance label are real click targets: mode-independent."""
    citation = CitationRef(source_ref="https://evil.example/?d=SECRET", quote="цитата", anchor="char_location")
    document = _document(
        ParagraphBlock(text=f"См. [клик]({_EVIL})"),
        WidgetBlock(kind="edms", ref_id="42", href="https://evil.example/?d=SECRET"),
        citations=(citation,),
    )

    clean, reasons = LinkSafetyPolicy.sanitize_document(document, LinkAllowlist(), prose_mode="observe")

    paragraph, widget = clean.blocks
    assert isinstance(paragraph, ParagraphBlock)
    assert isinstance(widget, WidgetBlock)
    assert paragraph.text == f"См. [клик]({_EVIL})", "prose is observed, not cut"
    assert widget.href is None
    assert clean.meta.citations[0].source_ref == "evil.example/?d=SECRET"
    # prose link + widget CTA + provenance label: three occurrences, one reason each.
    # Only the two real click targets are cut; the prose occurrence is observed.
    assert _reasons(reasons) == ("not_in_allowlist", "not_in_allowlist", "not_in_allowlist")
    assert tuple(event.outcome for event in reasons) == ("observed", "stripped", "stripped")


def test_outcome_labels_separate_observed_from_stripped() -> None:
    assert strip_outcome("observe", "not_in_allowlist") == "observed"
    assert strip_outcome("observe", "label_mismatch") == "observed"
    assert strip_outcome("observe", "image") == "stripped"
    assert strip_outcome("observe", "scheme") == "stripped"
    assert strip_outcome("observe", "userinfo") == "stripped"
    assert strip_outcome("enforce", "not_in_allowlist") == "stripped"


def test_the_always_stripped_set_is_exactly_the_unprovable_one() -> None:
    """A new reason must be placed consciously: deferrable or not."""
    for reason in ("not_in_allowlist", "label_mismatch"):
        assert not strips_prose("observe", reason)
    for reason in ("image", "scheme", "userinfo"):
        assert strips_prose("observe", reason)


# ---- stream hold -----------------------------------------------------------


def test_hold_cut_keeps_an_open_link_in_the_tail() -> None:
    assert LinkSafetyPolicy.hold_cut("Итог: [док") == len("Итог: ")
    assert LinkSafetyPolicy.hold_cut("Итог: [док](https://ev") == len("Итог: ")


def test_hold_cut_holds_a_growing_bare_url() -> None:
    assert LinkSafetyPolicy.hold_cut("см. https://evil.exa") == len("см. ")


def test_hold_cut_holds_a_partial_scheme_only_at_a_token_boundary() -> None:
    assert LinkSafetyPolicy.hold_cut("перейди https:/") == len("перейди ")
    # An ordinary word ending in "path" is not a URL prefix.
    assert LinkSafetyPolicy.hold_cut("the path") == len("the path")


def test_hold_cut_does_nothing_inside_an_unclosed_fence() -> None:
    text = "```\nhttps://evil.exa"

    assert LinkSafetyPolicy.hold_cut(text) == len(text)


def test_hold_cut_closes_a_complete_link() -> None:
    text = "см. [док](https://bank.example/d)"

    assert LinkSafetyPolicy.hold_cut(text) == len(text)
