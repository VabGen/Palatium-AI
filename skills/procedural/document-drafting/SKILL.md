---
name: document-drafting
version: 1.0.1
category: documents
description: >-
  Official, legal and business documents. Триггеры: возражение, отзыв, заявление,
  исковых, требований, жалоба, ходатайство, договор, письмо, приказ, служебная,
  акт, протокол, суд, проект документа. Do NOT use for chat answers
  (answer-formatting).
---

# Document drafting

A legal or official document is read by an opponent and a judge, not by a friendly
reader. It is judged on completeness, internal consistency and the absence of invented
facts — in that order. Pretty formatting is worthless if a date was guessed.

## 1. Never invent a fact

Every unknown stays a visible placeholder in square brackets:

`[указать дату]`, `[номер дела]`, `[ФИО директора]`, `[сумма]`, `[наименование суда]`.

Rules:

- A guessed date, amount, name or case number is a defect, not a draft.
- Placeholder wording is the user's language; keep it short and unambiguous.
- State once, after the document, which placeholders must be filled before filing.
- If a required fact is unknown and the whole argument depends on it, ask before drafting.

## 2. Skeleton (order is the contract)

1. **Addressee** — court or authority, in the form the jurisdiction uses.
2. **Case identifier** — number and, when relevant, the judge.
3. **Parties** — the party being represented first, then the opposing party; legal
   address, registration number, bank details, phone — only those the user supplied.
4. **Title** — the document's own name in the jurisdiction's wording.
5. **Factual basis** — what happened, in date order, with document references.
6. **Grounds** — numbered sections, one legal argument each, each citing the norm and
   the fact that satisfies or breaks it.
7. **Prayers (просительная часть)** — numbered requests to the authority, each a single
   action the authority can actually take.
8. **Appendices** — enumerated, with copy counts.
9. **Signature block** — position, signature line, name, date.
10. **Note on placeholders** — plain text after the document, never inside it.

## 3. Grounds section: argument shape

Each numbered ground follows the same three moves:

1. **Norm** — the rule relied on, quoted or precisely paraphrased, with the article.
2. **Fact** — what in the case file satisfies or violates it, with the document and date.
3. **Consequence** — what follows for the request: reject, leave without consideration,
   recover costs.

A ground without a fact is an opinion; a ground without a norm is a complaint. Both are
removed rather than padded.

When the same ground has alternative factual scenarios, present them as explicit
alternatives (`Вариант А` / `Вариант Б`) and mark which one still needs the user's
confirmation — never silently pick one.

## 4. Register

- Official register: no first person singular, no rhetorical questions, no exclamation.
- The document speaks for the party: "Ответчик возражает…", not "я думаю…".
- Numbers: amounts with currency and words where the jurisdiction requires it; dates in
  the local format; article references exactly as the code writes them.
- No bullets where the genre expects numbered paragraphs; no emoji, no bold-soup.
- Section headings are the document's own parts, not decorative titles.

## 5. Workflow

1. Identify the genre and the party the user represents. If either is unclear — ask.
2. Collect the facts the user supplied; list the missing ones as placeholders.
3. Build the skeleton before writing any argument.
4. Write the factual basis from the supplied documents only.
5. Write the grounds: one norm + one fact + one consequence each.
6. Write the prayers as actions available to the authority.
7. Close with appendices, signature and the placeholder note.
8. Self-check against `reference.md`; fix before delivering.

## 6. Quality gates

- Every date, amount and name is either supplied by the user or a visible placeholder.
- Every ground has a norm, a fact and a consequence.
- Every prayer is an action the authority can grant.
- The party being represented is consistent throughout (never switches sides).
- Appendices match the documents actually referenced in the body.
- Placeholder note lists exactly the placeholders left in the text.
- No invented case law, no invented article numbers.

## 7. Anti-patterns

- Filling an unknown date to make the text read smoothly.
- Mixing the represented party and the opponent in one sentence.
- A "legal grounds" list of norms with no facts attached.
- Prayers that ask for things the authority has no power to grant.
- A template from another jurisdiction applied without saying so.
- A document that ends with advice instead of a signature block.

Detailed checklist and section examples: read `reference.md` with `skill_reference`.
