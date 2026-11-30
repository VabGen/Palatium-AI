# answer-formatting — reference

Worked examples and the reasons behind each rule. Rules live in `SKILL.md`; this file
answers "why" and "what does a good one look like".

## Answer-first, in practice

Bad (report chrome over one fact):

> ## Ситуация
> Пользователь спрашивает о сроке поставки. Рассмотрим документы.
> ## Вывод
> Срок — 10 рабочих дней.

Good:

> Срок поставки по договору — 10 рабочих дней с даты предоплаты.
>
> Дата отсчёта — 12.03.2026, то есть последний день 26.03.2026.

Why: the reader stops after the first sentence when it is enough. Everything below is
for the reader who wants proof, not for the reader who wants the answer.

## When a heading is earned

- One fact or one sentence → no heading.
- Two sentences on one topic → still no heading, it is a paragraph.
- A topic that needs a second paragraph, a list or a table → heading + body.
- More than six headings → the answer is a document, not a reply; group sections.

A heading over two sentences is the single most common "form letter" signal.

## Table, list or prose

| You have | Use |
|---|---|
| 3+ objects, 2+ attributes each | table, attribute in column 0 |
| 2 objects, 1 difference | one sentence |
| parallel points, no shared attributes | bullet list |
| ordered actions the user performs | steps, one continuous list |
| fields of one object (parties, dates, amounts) | kv panel, bold label + colon |

A table with two rows and one column is a sentence with extra borders.

## Citations

- Place after the punctuation of the claim: `Срок — 10 дней [1].`
- Never inside bold, italic or code: `**10 дней [1]**` breaks the anchor.
- One marker per claim, not per sentence and not per paragraph.
- Never cite a source that was not read this turn, even if it is in the catalog.
- The number must resolve to a source the UI can open; a dead marker is worse than none.

## Length by question type

| Question | Target |
|---|---|
| why / what happened | 1–3 sentences + one line of evidence |
| how do I | at most 6 steps |
| compare | table + at most one takeaway paragraph |
| draft | the draft only |
| analysis | as long as the evidence requires, no padding |

Padding is any sentence that survives after deleting it and changes nothing.

## The closing line

One offer, tied to the answer: "Разбить по позициям?" or "Показать расчёт целиком?".
Not a summary, not an apology, not "если нужно что-то ещё — обращайтесь".

## Self-check (deterministic)

1. Delete the first sentence — is the answer gone? If not, the lead was padding.
2. Delete each heading — does the body still read? If yes, the heading was decoration.
3. Delete the last paragraph — is anything lost? If not, it was a summary.
4. Count bold spans per paragraph: more than one is emphasis inflation.
