# src/palatium_ai/domain/policies/address_formality.py

"""Кто владеет регистром обращения «вы/ты» (C4 аудита 20.11).

Зачем политика. Регистр выбирал писатель заново каждый ход: «Здравствуйте… вы» и
«Привет… ты» в одном треде — это не дрейф стиля, а отсутствие владельца. Теперь регистр —
поле ``TurnState``, и единственный источник свидетельства — **слова самого пользователя**:
если он говорит «ты», ответ обязан держать «ты»; если «вы» — «вы».

Что политика **не** делает:

* не угадывает по императиву («проанализируй» ↔ «проанализируйте»): форма глагола без
  местоимения слишком часто совпадает с цитатой/документом, а ложный регистр хуже
  отсутствия решения;
* не решает спор: если в одной реплике есть обе формы, свидетельство противоречиво —
  ``None``, и состояние не переписывается (текущий регистр сохраняется);
* не смотрит на прозу ответа: ответ — наш собственный выбор, а не слова пользователя.
"""

from __future__ import annotations

import re

from typing import Literal

from palatium_ai.domain.policies.locale import ReplyLocalePolicy

#: Местоимения и притяжательные формы 2-го лица. Список закрытый: это словарь языка, а не
#: эвристика на окончаниях (см. докстроку модуля).
_INFORMAL_TOKENS = (
    "ты",
    "тебя",
    "тебе",
    "тобой",
    "тобою",
    "твой",
    "твоя",
    "твоё",
    "твое",
    "твои",
    "твоего",
    "твоей",
    "твоему",
    "твоим",
    "твоих",
    "твоём",
    "твоем",
    "твою",
)
_FORMAL_TOKENS = (
    "вы",
    "вас",
    "вам",
    "вами",
    "ваш",
    "ваша",
    "ваше",
    "ваши",
    "вашего",
    "вашей",
    "вашему",
    "вашим",
    "ваших",
    "вашем",
    "вашу",
)

#: Границы — кириллические буквы, поэтому «высоко»/«тысяча»/«выбор» не дают свидетельства.
_CYRILLIC = "а-яё"


def _token_pattern(tokens: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(tokens)
    return re.compile(rf"(?<![{_CYRILLIC}])(?:{alternatives})(?![{_CYRILLIC}])", re.IGNORECASE)


_INFORMAL_RE = _token_pattern(_INFORMAL_TOKENS)
_FORMAL_RE = _token_pattern(_FORMAL_TOKENS)

DetectedAddressFormality = Literal["informal", "formal"]


class AddressFormalityPolicy:
    """Pure policy: which register the user's own words prove, or ``None``."""

    @staticmethod
    def detect(text: str) -> DetectedAddressFormality | None:
        """Evidence from this message only; code fences and protocol envelopes are skipped."""
        prose = ReplyLocalePolicy.strip_non_prose(text)
        informal = _INFORMAL_RE.search(prose) is not None
        formal = _FORMAL_RE.search(prose) is not None
        if informal == formal:
            # Neither form is evidence; both together are a contradiction, not a choice.
            return None
        return "informal" if informal else "formal"


__all__ = ["AddressFormalityPolicy", "DetectedAddressFormality"]
