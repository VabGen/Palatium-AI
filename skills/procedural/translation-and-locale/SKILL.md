---
name: translation-and-locale
version: 1.0.1
category: localization
description: >-
  Translate and localise. Триггеры: переведи, перевод, локализация, язык,
  английский, русский, транслитерация, термины, стиль текста, адаптируй.
---

# Translation and locale

Translation is a meaning transfer with a register attached. A sentence that is correct
word by word and wrong in tone is a failed translation.

## 1. Order of operations

1. **Terms first** — list the domain terms and decide one rendering each, then keep it
   everywhere. Two renderings of one term is the most common defect.
2. **Names and identifiers last-mile untouched** — product names, codes, numbers,
   article references, e-mail and URLs are copied, never translated.
3. **Register** — match the target genre (formal letter, chat answer, legal document).
4. **Read the result as a native text** — restructure a sentence rather than keep a calque.

## 2. Invariants

- Numbers keep their value and unit; decimal and thousands separators follow the target
  locale, the value never changes.
- Dates are reformatted, never reinterpreted (03.04 vs 04.03 is a defect, not a style).
- Legal references keep their numbering; a translated article number is a factual error.
- Quotations stay verbatim in the source language when the reader may need to search them,
  with the translation alongside.
- Abbreviations are expanded on first use in the target language.

## 3. Untranslatable content

When a term has no accepted target-language equivalent: keep the source term, give the
translation in parentheses once, then use the source term. Never invent a calque that
the reader must decode.

## 4. Quality gates

- One rendering per term across the whole text.
- No number, date or identifier changed.
- Register consistent throughout.
- No sentence that only makes sense if read in the source language.
- Nothing added that was not in the source, nothing dropped silently.

## 5. Anti-patterns

- Literal calques that are grammatically valid and semantically wrong.
- Translating a product name or a contract number.
- Switching register mid-text.
- Reformatting a date and changing its meaning.
- Summarising instead of translating.
