# 0028. Диалог — истина писателя; шаблон social retired

- **Статус:** accepted
- **Дата:** 2026-12-01
- **Правило-владелец:** 000-answer-constitution (I5, I13, I20); 055 axes

## Контекст

Живой ассистент терял контекст длинного диалога и закрывал аварийные social-пути
шаблонной репликой («Привет, …» / «Я на связи.»). Точечные сценарные костыли
(elliptical rewrite, spoken-echo repair, content-фильтры истории под города)
маскировали системный дефект: писатель получал урезанную/переписанную картину
диалога, а не сами целые реплики.

Владелец утвердил: шаблона нет ни на одном аварийном social-пути; живой голос
пишет модель; при исчерпании бюджета — честный выход. Контекст держится
контрактом «диалог = истина писателя», а не phrase-list’ами.

## Решение

1. **Social template retirement.** `social_conversation` выходит из
   `DETERMINISTIC_EXHAUSTION_KINDS`. `budget_exhausted_writer: honest_exit`.
   `render_social_greeting` / `renders_deterministic_social` → `None` / `False`.
   Meta-leak tripwire (I20) остаётся: repair = keep body + `requires_review`
   (title drop), никогда подмена на canned greeting.
2. **I13 / I20.** Исчерпанный social-ход обязан вернуть терминальный ответ со
   статусом `partial` и текстом лимита — не `success` с шаблоном приветствия.
   Ратифицированные тесты измеряют этот контракт.
3. **Сценарные костыли удалены** (этап 1): `EllipticalMovePolicy`,
   `SpokenEchoPolicy` + formatter repair-hook, content-фильтры истории
   (`_with_shared_activity_transcript` / board-confusable facts), три
   scenario-примера Intent («тебе на в» / «это мой ответ» / «жодино»),
   cities-assertions в smoke. Prior-bound spoken turn читает целые реплики
   окна без фильтра по содержимому.
4. **Этап 3 (код).** Один владелец (`build_formatter_dialog_messages`) собирает
   историю как `list[Message]` целыми ходами; бюджет —
   `FORMATTER_DIALOG_MAX_TOKENS` из model registry; overflow →
   `limit_history_with_compaction` (`system`/`compaction`, extractive head).
   Писатель видит verbatim ask (`raw_user_text`), rewrite остаётся в
   `context_packet.user_text` для retrieval/routing. Инвариант **I23** +
   after-baseline `evals/baselines/conversation-hold-2026-12-01-after/`.

Поправка ADR 0020 от 2026-12-01 по пункту retirement **ратифицируется этим ADR**;
дальнейшие изменения голоса social — только новым ADR.

## Рассмотренные альтернативы

- **Вернуть шаблон на exhaustion/meta-leak** — отвергнуто владельцем: шаблон
  притворяется, что модель ответила; KPI живости (SLO-V1) снова растёт от
  детерминированной прозы.
- **Лечить контекст промптом / phrase-list’ами сценариев** — отвергнуто
  конституцией (запрет лечения контекстных багов промптом) и 055 (нет
  scenario hardcode).
- **Менять tier писателя без замера** — отвергнуто: selective mid (B) только после
  latency+quality артефактов и явного «да» владельца; до этого mid в прод-путь
  не катить.

## Поправка 2026-12-01 (этап 4, B H1)

1. **`title_on_utterance`:** `drop_title` — тихий strip без `requires_review`;
   `replace` — keep body + review; canned greeting запрещён.
2. **H1:** метрика `palatium_hitl_decision_total{outcome,purpose}` + алерт на
   аномальную долю deny; поведение HITL без изменений.
3. **B:** замер `artifacts/writer-tier/20261201T193217Z/` (cache-bypass, N=100/tier);
   wiring `policy.tier`→Formatter готов, kill-switch `writer_tier_from_policy: false`.
   На текущем gateway `tier-small`≡`tier-mid` upstream (`openai/generative-model`) —
   selective mid = **no-op по модели**; включать только после разных upstream + явного «да».
4. **H3** (следующий): propose-then-HITL + decision-eval — отдельный ADR после B.

## Последствия

- Проще: один голос social (модель); аварийный путь честный; меньше сценарных
  политик в domain.
- Дороже: без шаблона exhaustion social всегда `partial`; meta-leak оставляет
  тело под review вместо «безопасной» подмены.
- Спека: `.cursor/plans/conversation-first-writer.md`.
