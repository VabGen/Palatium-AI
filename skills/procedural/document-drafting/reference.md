# document-drafting — reference

Checklist and section anatomy for official / legal documents. Rules live in `SKILL.md`.

## Pre-flight questions (ask before drafting)

Ask only what changes the document; anything else becomes a placeholder.

1. Which party does the user represent? (determines voice and prayers)
2. Which authority and which case number?
3. Which facts does the user have documents for, and which are only statements?
4. Which outcome does the user actually want from the authority?
5. Which jurisdiction's wording and article numbering applies?

If the user cannot answer 1 or 2, the document cannot be drafted — a template with
guessed parties is worse than a question.

## Section anatomy

### Header

```
В [наименование суда]
Дело № [номер дела]

[Роль стороны]: [наименование], [адрес], [номер], [банк], [телефон]
[Роль стороны]: [ФИО / наименование], [адрес]
```

- The represented party comes first, always.
- Registration and bank data only when the user supplied them; otherwise placeholder.
- The title is the genre's own name, not a marketing headline.

### Factual basis

- Strict date order.
- Each fact carries its document: "согласно акту от [дата]".
- No conclusions in this section — conclusions belong to the grounds.
- No adjectives that a court cannot verify.

### Grounds

```
N. [Краткое название основания]

[Норма] — [статья, часть], дословно или точно.
[Факт] — что именно в материалах дела этому соответствует или противоречит.
[Следствие] — что из этого следует для заявленного требования.
```

Alternatives:

```
Вариант А: [фактический сценарий 1] — следствие.
Вариант Б: [фактический сценарий 2] — следствие.
[Указать, какой вариант подтверждён.]
```

### Prayers

```
ПРОШУ:
1. [Действие, которое вправе совершить орган.]
2. [Действие.]
```

- One action per item.
- Verb first: отказать, оставить без рассмотрения, взыскать, истребовать, назначить.
- Nothing the authority cannot grant (no "признать позицию ответчика верной").

### Appendices and signature

```
Приложения:
1. [Документ] — [N] экз.
2. [Документ] — на [N] л.

[Должность] ______________ / [ФИО] /
«__» __________ [год] г.
```

- Copy counts match what the procedural code requires for the number of parties.
- The signature line is never filled with a name the user did not supply.

## Placeholder discipline

| Situation | Correct |
|---|---|
| date unknown | `[указать дату]` |
| amount unknown | `[сумма]` |
| party name unknown | `[наименование ответчика]` |
| norm number uncertain | ask; do not guess an article |
| fact uncertain | `[уточнить: завершено / не начато / в процессе]` |

After the document, one plain paragraph:

> Перед подачей заполните: [перечень]. Остальные данные взяты из приложенных документов.

Never explain placeholders inside the document body — the body must read as a finished
document once they are filled.

## Consistency self-check

1. Party roles never swap between sections.
2. Every appendix is referenced in the body, and every referenced document is appended.
3. Every ground has norm + fact + consequence.
4. Every prayer is grantable by the addressee.
5. Every number in the body appears once, consistently (case, amounts, counts).
6. Placeholder list equals the placeholders actually present.
7. No invented article, case law or date.

## Defects to remove on sight

- A conclusion inside the factual basis.
- A ground that is only a norm quotation.
- A prayer phrased as a statement ("ответчик не согласен").
- Two different spellings of the same party.
- An appendix count that does not match the number of parties.
- A placeholder silently replaced with a plausible value.
