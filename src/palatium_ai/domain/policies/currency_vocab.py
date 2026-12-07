# src/palatium_ai/domain/policies/currency_vocab.py

"""Currency vocabulary as *data*: ISO 4217 codes, symbols, and Russian word forms.

Why not a regex literal in the extractor: the old pattern enumerated three codes and
``руб``/``тенге``/``€``/``$``, so a lease priced in ``BYN`` or an invoice in ``KZT`` was
invisible, and every new currency meant a new branch in the extractor (a scenario-shaped
fix). The three tables below are the reference data; :func:`currency_marker_pattern`
turns them into one alternation. Adding a currency is a row here, not a code path.

The word table lists *morphological* alternatives (``рубл(?:ь|я|ю|…)``) rather than a bare
stem: ``рубл[а-яё]*`` would also match «рубленый», and ``сум[а-яё]*`` would match «сумму»,
turning an ordinary word into a price. Each pattern is wrapped with Cyrillic/ASCII
lookarounds so it matches a whole word only.
"""

from __future__ import annotations

import re

#: Active ISO 4217 alphabetic codes. ``XXX``/``XTS`` are included because documents do
#: quote them; metals and fund codes are not used in contracts but cost nothing here.
ISO_4217_CODES: frozenset[str] = frozenset(
    {
        "AED",
        "AFN",
        "ALL",
        "AMD",
        "ANG",
        "AOA",
        "ARS",
        "AUD",
        "AWG",
        "AZN",
        "BAM",
        "BBD",
        "BDT",
        "BGN",
        "BHD",
        "BIF",
        "BMD",
        "BND",
        "BOB",
        "BOV",
        "BRL",
        "BSD",
        "BTN",
        "BWP",
        "BYN",
        "BZD",
        "CAD",
        "CDF",
        "CHE",
        "CHF",
        "CHW",
        "CLF",
        "CLP",
        "CNY",
        "COP",
        "COU",
        "CRC",
        "CUC",
        "CUP",
        "CVE",
        "CZK",
        "DJF",
        "DKK",
        "DOP",
        "DZD",
        "EGP",
        "ERN",
        "ETB",
        "EUR",
        "FJD",
        "FKP",
        "GBP",
        "GEL",
        "GHS",
        "GIP",
        "GMD",
        "GNF",
        "GTQ",
        "GYD",
        "HKD",
        "HNL",
        "HTG",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "IQD",
        "IRR",
        "ISK",
        "JMD",
        "JOD",
        "JPY",
        "KES",
        "KGS",
        "KHR",
        "KMF",
        "KPW",
        "KRW",
        "KWD",
        "KYD",
        "KZT",
        "LAK",
        "LBP",
        "LKR",
        "LRD",
        "LSL",
        "LYD",
        "MAD",
        "MDL",
        "MGA",
        "MKD",
        "MMK",
        "MNT",
        "MOP",
        "MRU",
        "MUR",
        "MVR",
        "MWK",
        "MXN",
        "MXV",
        "MYR",
        "MZN",
        "NAD",
        "NGN",
        "NIO",
        "NOK",
        "NPR",
        "NZD",
        "OMR",
        "PAB",
        "PEN",
        "PGK",
        "PHP",
        "PKR",
        "PLN",
        "PYG",
        "QAR",
        "RON",
        "RSD",
        "RUB",
        "RWF",
        "SAR",
        "SBD",
        "SCR",
        "SDG",
        "SEK",
        "SGD",
        "SHP",
        "SLE",
        "SLL",
        "SOS",
        "SRD",
        "SSP",
        "STN",
        "SVC",
        "SYP",
        "SZL",
        "THB",
        "TJS",
        "TMT",
        "TND",
        "TOP",
        "TRY",
        "TTD",
        "TWD",
        "TZS",
        "UAH",
        "UGX",
        "USD",
        "USN",
        "UYI",
        "UYU",
        "UYW",
        "UZS",
        "VED",
        "VES",
        "VND",
        "VUV",
        "WST",
        "XAF",
        "XAG",
        "XAU",
        "XBA",
        "XBB",
        "XBC",
        "XBD",
        "XCD",
        "XDR",
        "XOF",
        "XPD",
        "XPF",
        "XPT",
        "XSU",
        "XTS",
        "XUA",
        "XXX",
        "YER",
        "ZAR",
        "ZMW",
        "ZWL",
    }
)

#: Symbols that stand alone as a currency marker. Escape-free by construction (all are
#: single code points), but ``re.escape`` is applied anyway so a future multi-char symbol
#: (``руб.``) cannot become a wildcard.
CURRENCY_SYMBOLS: tuple[str, ...] = (
    "₽",
    "$",
    "€",
    "£",
    "¥",
    "₸",
    "₴",
    "₾",
    "₼",
    "₺",
    "₩",
    "₹",
    "₫",
    "฿",
    "₪",
    "₦",
    "₱",
    "₲",
)

#: Adjectives that qualify a currency word («белорусских рублей», «долларов США»).
#: Kept separate so the amount regex does not have to allow *any* word between the sum
#: and the currency — that would make «5 000 тонн угля» a price if a currency followed.
CURRENCY_QUALIFIERS: tuple[str, ...] = (
    r"белорусск[а-яё]*",
    r"российск[а-яё]*",
    r"казахстанск[а-яё]*",
    r"американск[а-яё]*",
    r"европейск[а-яё]*",
    r"узбекск[а-яё]*",
    r"украинск[а-яё]*",
    r"грузинск[а-яё]*",
    r"армянск[а-яё]*",
    r"азербайджанск[а-яё]*",
    r"туркменск[а-яё]*",
    r"киргизск[а-яё]*",
    r"таджикск[а-яё]*",
    r"молдавск[а-яё]*",
    r"британск[а-яё]*",
    r"японск[а-яё]*",
    r"китайск[а-яё]*",
    r"швейцарск[а-яё]*",
)

#: Russian/English word forms. Each entry is a complete *word* pattern: the extractor
#: wraps it with word lookarounds, so a stem must spell its own endings.
CURRENCY_WORD_PATTERNS: tuple[str, ...] = (
    r"рубл(?:ь|я|ю|ем|е|ей|ям|ами|ях)?",
    r"руб\.?",
    r"б\.?\s?р\.",
    r"доллар(?:а|у|ом|е|ы|ов|ам|ами|ах)?(?:\s+сша)?",
    r"евро",
    r"тенге",
    r"гривн(?:а|ы|е|у|ой|ам|ами|ах)?",
    r"злот(?:ый|ого|ому|ым|ом|ые|ых|ым|ыми)?",
    r"крон(?:а|ы|е|у|ой|ам|ами|ах)?",
    r"франк(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"иен(?:а|ы|е|у|ой|ам|ами|ах)?",
    r"юан(?:ь|я|ю|ем|е|ей|ям|ами|ях)?",
    r"рупи(?:я|и|ю|ей|ям|ями|ях)?",
    r"песо",
    r"лари",
    r"драм(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"манат(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"сом(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"динар(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"риал(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"шекел(?:ь|я|ю|ем|е|ей|ям|ами|ях)?",
    r"форинт(?:а|у|ом|е|ов|ам|ами|ах)?",
    r"(?:ruble|rouble|dollar|euro|tenge|hryvnia|zloty|franc|yen|yuan|rupee|peso|lari|dram|manat|som|dinar|riyal|shekel|forint)s?",
)


def currency_marker_pattern() -> str:
    """One alternation matching any currency marker in the vocabulary tables."""
    codes = "|".join(sorted(ISO_4217_CODES))
    symbols = "|".join(re.escape(symbol) for symbol in CURRENCY_SYMBOLS)
    words = "|".join(CURRENCY_WORD_PATTERNS)
    qualifiers = "|".join(CURRENCY_QUALIFIERS)
    return (
        rf"(?:"
        rf"(?<![A-Za-z])(?:{codes})(?![A-Za-z])"
        rf"|(?:{symbols})"
        rf"|(?<![A-Za-zА-Яа-яЁё])(?:(?:{qualifiers})\s+)?(?:{words})(?![A-Za-zА-Яа-яЁё])"
        rf")"
    )


#: Pre-compiled standalone matcher, for callers that only need "is this a currency?".
CURRENCY_MARKER = re.compile(currency_marker_pattern(), re.IGNORECASE)


__all__ = [
    "CURRENCY_MARKER",
    "CURRENCY_SYMBOLS",
    "CURRENCY_WORD_PATTERNS",
    "ISO_4217_CODES",
    "currency_marker_pattern",
]
