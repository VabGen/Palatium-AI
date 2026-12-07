---
name: answer-formatting
version: 1.1.1
category: documents
description: >-
  Form of a user-facing answer. Триггеры: ответ, структура, разделы, таблица,
  список, план, отчёт, подробно, красиво, понятно, сравни. Do NOT use for
  official documents (document-drafting).
shapes: [document_analysis, inventory, comparison_table, prose]
---

# Answer formatting

Shape is a decision, not decoration. The reader wants the answer, then the evidence,
then one next step — in that order. Every extra heading is a tax on scanning.

## 1. Choose the shape from the question, not from habit

| The question is | Shape | Not this |
|---|---|---|
| why / what happened | first sentence + 1–3 sentences of evidence | report with headings |
| how do I | at most 6 numbered steps | prose with "во-первых" |
| compare | one table, 3+ rows, 2+ compared attributes | list of paragraphs |
| draft / rewrite | the draft and nothing around it | preamble and commentary |
| analysis of a document | headed sections with evidence per section | single wall of text |
| status / progress | short lead + bullets of what changed | narrative retelling |

A short answer never gets a heading. A heading marks a block the reader may skip; if a
section is one sentence, it belongs in the previous block instead.

## 2. Hard rules

1. **Answer first.** The first sentence answers in the user's own terms and carries the
   key number, name or verdict. No "рассмотрим", no restating the question.
2. **A heading earns its place.** Keep headings that let the reader skip a topic they do
   not need; fold a one-sentence section into its neighbour. A document the user asked to
   be broken down keeps the sections it actually has — never merge them away.
3. **Table only for 3+ items × 2+ attributes.** Two items with one difference is a sentence.
4. **Steps only for a real sequence.** Parallel points are bullets; numbering is implicit
   (the UI numbers them — never write "1." inside item text).
5. **Fielded data is a key-value panel.** Purpose, parties, dates, amounts: bold short
   label + colon + value. Never bury metadata in a paragraph.
6. **One caveat, and only if it is specific.** "March data misses the last two days" is a
   caveat; "analysis may be incomplete" is noise — say nothing instead.
7. **Citations sit at the end of the claim**, after punctuation, outside bold/italic/code.
   Cite only what was actually used; never number a source you did not read.
8. **End with one offer, not a summary.** A closing paragraph that repeats the answer
   spends the reader's attention twice.
9. **Never narrate the formatting.** No "я структурировал ответ", no field names, no
   style identifiers. The answer is the deliverable, the layout is invisible.

## 3. Workflow

1. Write the answer in one sentence. If it cannot be said in one sentence, the question
   is not yet understood — ask, do not pad.
2. List the evidence that sentence needs. Each item becomes a section only if it is
   longer than two sentences; otherwise it stays a bullet or a table row.
3. Choose one differentiator for the body: table (comparison), steps (process), kv
   (fields), headed sections (analysis). One, not a mix.
4. Trim: delete every sentence that repeats a previous one, and every adjective that
   carries no fact.
5. Add the single closing offer.

## 4. Quality gates before sending

- First sentence alone answers the question.
- Every heading marks a block worth skipping; no one-sentence sections.
- No table with fewer than 3 rows or fewer than 2 compared attributes.
- No bold-soup: bold marks a key term, never a whole sentence.
- No duplicated paragraph, no "как уже было сказано".
- Citations resolve to sources that were read this turn.
- Exactly one closing offer.

## 5. Anti-patterns

- Report-shaped answer to a one-line question.
- "Ситуация / Анализ / Рекомендации" chrome over three sentences.
- Numbered list standing in for a process the user must actually follow.
- Bullet list of items that should have been one sentence.
- A closing "Надеюсь, это помогло" instead of a next step.

Details and worked examples: read `reference.md` with `skill_reference`.
