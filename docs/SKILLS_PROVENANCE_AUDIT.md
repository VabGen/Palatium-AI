# Аудит провенанса и лицензий навыков (K0, часть 1)

Status: **read-only аудит**. Ни один пакет, lock, конфиг или файл `skills/` не изменён.
Замер: 2026-12-07, ветка `dev`, 84 пака в `skills/procedural/`.

## Как воспроизвести

```bash
# 1. инвентарь: файлы, sha256, LICENSE/NOTICE, упоминания лицензий
uv run python scripts/check_skill_scripts.py          # вендорные scripts/ под провенанс-гейтом
uv run python scripts/check_skills_lock.py --strict   # SKILL.md против skills-lock.json
# 2. хеши сверяются ПОСЛЕ нормализации CRLF -> LF (на Windows checkout приходит CRLF):
#    83 из 84 совпали только в нормализованном виде, 1 совпал сырым.
```

## Метод классификации (воспроизводимый)

| Класс | Условие |
|---|---|
| ясная открытая лицензия | в `SKILL.md` есть провенанс-комментарий с upstream URL **и** названной лицензией, либо в пакете лежит LICENSE/NOTICE |
| собственный пакет | папки нет в `skills/procedural/.kimi-import.json` и её нет в списке выкуренных вручную из ADR-0036 |
| лицензия не указана | пакет есть в `.kimi-import.json`, sha256 `SKILL.md` совпал, но LICENSE/NOTICE и поля лицензии нет |
| происхождение неясно | пакета нет в манифесте, но его происхождение описано только прозой ADR-0036 (три выкуренных пака) |
| извлечено из продукта | содержимое скопировано из проприетарного продукта — **не обнаружено ни одного случая** |

`LICENSE`/`NOTICE`/`COPYING` в папках паков: **0 файлов на 84 пака**. Поля `license`/`licence`
во frontmatter: **0 паков** (четыре upstream-комментария заявляют «added license field», но в
текущем frontmatter поля нет — комментарий расходится с файлом).

## Распределение по классам

| Класс | Паков | Пакеты |
|---|---|---|
| лицензия не указана | 61 | `ad-creative`, `adhd-assistant`, `anki-card-maker`, `api-shape-explorer`, `chart-image`, `churn-prevention`, `cite-style-converter`, `code-to-diagram`, `competitor-analysis`, `copy-editing`, `copywriting`, `cross-examine`, `cross-platform-adapter`, `cv-tailor`, `deep-module-refactor`, `dev-guide-generator`, `domain-glossary`, `ecom-listing-copywriter`, `edge-tts`, `email-newsletter-builder`, `equity-research`, `financial-statement-analyzer`, `fund-risk-compare`, `html-mailer-builder`, `humanizer`, `investor-pitch-planner`, `iso-27001-evidence-collection`, `keynote-composer`, `landing-page-scaffold`, `legal-risk-assessment`, `localization-toolkit`, `mock-interview-drill`, `podcast-episode-writer`, `pricing-strategy`, `product-spec-writer`, `professional-email-composer`, `project-sizing-guide`, `regulatory-audit-generator`, `saas-metrics-coach`, `scientific-problem-selection`, `seo-audit`, `seo-content-writer`, `sprint-plan-builder`, `sql-insight`, `stock-signal-analyzer`, `story-map-builder`, `structured-minutes`, `sun-path`, `support-response-writer`, `terraform-deploy-pitfalls`, `test-driven-dev`, `test-suite-architect`, `timeline-builder`, `tos-clause-scanner`, `translation-craft`, `value-investing-scorecard`, `video-quality-diff`, `weighted-scorer`, `whatsapp-integration`, `work-recap-writer`, `x-thread-crafter` |
| собственный пакет | 16 | `academic-writing`, `answer-formatting`, `business-correspondence`, `code-explanation`, `data-analysis`, `document-drafting`, `hitl-irreversible`, `marketing-copy`, `meeting-minutes`, `memory-os-write`, `plan-and-okr`, `presentation-outline`, `product-spec`, `report-writing`, `research-brief`, `translation-and-locale` |
| ясная открытая лицензия | 4 | `campaign-plan`, `content-research-writer`, `process-doc`, `theme-factory` |
| происхождение неясно (выкурено вручную, лицензия не указана) | 3 | `code-mentor`, `scholarly-writing-refiner`, `secure-code-review` |

**К удалению (помечены, не удалены): 64 из 84.**
Классы «ясная открытая лицензия» (4) и «собственный пакет» (16) — единственные, что не в списке.

## Происхождение: что подтверждено, а что нет

- `.kimi-import.json` содержит **65 записей**; на диске 84 папки, из них 19 без записи (16 собственных + 3 выкуренных).
- У всех 65 импортированных **sha256 `SKILL.md` совпал** с манифестом; у всех 84 — с `skills-lock.json`.
- `origin` в манифесте — это имя zip-файла (`zip:<name>.zip`), записанное импортёром. На момент
  первой версии этого аудита zip-архивов в репозитории не было; **2026-12-07 они заморожены** в
  `skills/procedural/_origin/` (69 файлов, sha256 + размер по каждому — в разделе
  «Исходные zip: заморожены 2026-12-07» ниже). Хеш `origin.md` пака сверяется с хешем
  `SKILL.md` внутри соответствующего zip.
- Значит цепочка провенанса обрывается на «zip, скачанный владельцем с `kimi.ai/skills`» (ADR-0036): каталог-источник, автор пака, upstream-репозиторий и лицензия **не подтверждены ничем, кроме имени файла и хеша**.
- Для 4 паков upstream назван в провенанс-комментарии и это единственное документальное подтверждение лицензии: `campaign-plan`, `process-doc`, `theme-factory` (anthropics, Apache-2.0) и `content-research-writer` (ComposioHQ/awesome-claude-skills, Apache-2.0). Текст самой лицензии в пакетах отсутствует.
- Для 3 выкуренных (`code-mentor`, `scholarly-writing-refiner`, `secure-code-review`) в ADR-0036 указано только «выкурены вручную из тех же zip»; upstream, автор и лицензия не названы.

## Вендорные скрипты

- Паков со `scripts/` или `bin/`: **25**; файлов: **39**, из них `.py`: **34** (совпадает с ADR-0038: 25 паков / 39 файлов / 34 `.py`).
- Пакетов, у которых хотя бы в одном скрипте есть заголовок лицензии/копирайта: **0 из 25**. То есть лицензия вендорного кода не подтверждена ни для одного скрипта.
- Все папки со скриптами — записи `.kimi-import.json` (иначе `scripts/check_skill_scripts.py` падает), то есть скрипты пришли из тех же неподтверждённых zip.

| Пак | Файлов | Файлы |
|---|---|---|
| `anki-card-maker` | 1 | `scripts/generate_flashcards.py` |
| `chart-image` | 2 | `scripts/chart.mjs`, `scripts/package.json` |
| `churn-prevention` | 1 | `scripts/churn_impact_calculator.py` |
| `cite-style-converter` | 1 | `scripts/citation_formatter.py` |
| `code-to-diagram` | 1 | `scripts/analyze_codebase.py` |
| `edge-tts` | 3 | `scripts/config-manager.js`, `scripts/package.json`, `scripts/tts-converter.js` |
| `email-newsletter-builder` | 1 | `scripts/generate_newsletter.py` |
| `equity-research` | 4 | `scripts/chart_generator.py`, `scripts/embed_charts.py`, `scripts/report_validator.py`, `scripts/stock_chart_generator.py` |
| `financial-statement-analyzer` | 1 | `scripts/analyze_financials.py` |
| `fund-risk-compare` | 1 | `scripts/etf_screener.py` |
| `html-mailer-builder` | 1 | `scripts/generate_email_template.py` |
| `landing-page-scaffold` | 1 | `scripts/generate_landing_page.py` |
| `localization-toolkit` | 1 | `scripts/i18n_audit.py` |
| `pricing-strategy` | 1 | `scripts/pricing_modeler.py` |
| `project-sizing-guide` | 1 | `scripts/estimate_calculator.py` |
| `saas-metrics-coach` | 3 | `scripts/metrics_calculator.py`, `scripts/quick_ratio_calculator.py`, `scripts/unit_economics_simulator.py` |
| `sql-insight` | 1 | `scripts/sql_query_helper.py` |
| `stock-signal-analyzer` | 1 | `scripts/compute_indicators.py` |
| `story-map-builder` | 1 | `scripts/generate_story_map.py` |
| `structured-minutes` | 1 | `scripts/validate_minutes.py` |
| `sun-path` | 6 | `scripts/annual_sun_hours.py`, `scripts/comfort_calc.py`, `scripts/plot_sunpath.py`, `scripts/shadow_calc.py`, `scripts/sun_calc.py`, `scripts/terrain_shadow.py` |
| `test-suite-architect` | 2 | `scripts/calculate_metrics.py`, `scripts/init_qa_project.py` |
| `timeline-builder` | 1 | `scripts/generate_timeline.py` |
| `video-quality-diff` | 1 | `scripts/compare.py` |
| `weighted-scorer` | 1 | `scripts/decision_matrix.py` |

## Полная таблица (84 пака)

| Пак | Категория | Класс | В манифесте | origin | LICENSE/NOTICE | Скриптов |
|---|---|---|---|---|---|---|
| `chart-image` | analysis | лицензия не указана | да | `zip:chart-image.zip` | нет | — |
| `equity-research` | analysis | лицензия не указана | да | `zip:equity-research.zip` | нет | 4 |
| `financial-statement-analyzer` | analysis | лицензия не указана | да | `zip:financial-statement-analyzer.zip` | нет | 1 |
| `fund-risk-compare` | analysis | лицензия не указана | да | `zip:fund-risk-compare.zip` | нет | 1 |
| `iso-27001-evidence-collection` | analysis | лицензия не указана | да | `zip:iso-27001-evidence-collection.zip` | нет | — |
| `legal-risk-assessment` | analysis | лицензия не указана | да | `zip:legal-risk-assessment.zip` | нет | — |
| `regulatory-audit-generator` | analysis | лицензия не указана | да | `zip:regulatory-audit-generator.zip` | нет | — |
| `saas-metrics-coach` | analysis | лицензия не указана | да | `zip:saas-metrics-coach.zip` | нет | 3 |
| `scientific-problem-selection` | analysis | лицензия не указана | да | `zip:scientific-problem-selection.zip` | нет | — |
| `stock-signal-analyzer` | analysis | лицензия не указана | да | `zip:stock-signal-analyzer.zip` | нет | 1 |
| `sun-path` | analysis | лицензия не указана | да | `zip:sun-path.zip` | нет | 6 |
| `tos-clause-scanner` | analysis | лицензия не указана | да | `zip:tos-clause-scanner.zip` | нет | — |
| `value-investing-scorecard` | analysis | лицензия не указана | да | `zip:value-investing-scorecard.zip` | нет | — |
| `weighted-scorer` | analysis | лицензия не указана | да | `zip:weighted-scorer.zip` | нет | 1 |
| `anki-card-maker` | documents | лицензия не указана | да | `zip:anki-card-maker.zip` | нет | 1 |
| `cite-style-converter` | documents | лицензия не указана | да | `zip:cite-style-converter.zip` | нет | 1 |
| `cv-tailor` | documents | лицензия не указана | да | `zip:cv-tailor.zip` | нет | — |
| `dev-guide-generator` | documents | лицензия не указана | да | `zip:dev-guide-generator.zip` | нет | — |
| `humanizer` | documents | лицензия не указана | да | `zip:humanizer.zip` | нет | — |
| `keynote-composer` | documents | лицензия не указана | да | `zip:keynote-composer.zip` | нет | — |
| `podcast-episode-writer` | documents | лицензия не указана | да | `zip:podcast-episode-writer.zip` | нет | — |
| `product-spec-writer` | documents | лицензия не указана | да | `zip:product-spec-writer.zip` | нет | — |
| `professional-email-composer` | documents | лицензия не указана | да | `zip:professional-email-composer.zip` | нет | — |
| `support-response-writer` | documents | лицензия не указана | да | `zip:support-response-writer.zip` | нет | — |
| `timeline-builder` | documents | лицензия не указана | да | `zip:timeline-builder.zip` | нет | 1 |
| `work-recap-writer` | documents | лицензия не указана | да | `zip:work-recap-writer.zip` | нет | — |
| `api-shape-explorer` | engineering | лицензия не указана | да | `zip:api-shape-explorer.zip` | нет | — |
| `code-to-diagram` | engineering | лицензия не указана | да | `zip:code-to-diagram.zip` | нет | 1 |
| `deep-module-refactor` | engineering | лицензия не указана | да | `zip:deep-module-refactor.zip` | нет | — |
| `domain-glossary` | engineering | лицензия не указана | да | `zip:domain-glossary.zip` | нет | — |
| `edge-tts` | engineering | лицензия не указана | да | `zip:edge-tts.zip` | нет | 2 |
| `sql-insight` | engineering | лицензия не указана | да | `zip:sql-insight.zip` | нет | 1 |
| `terraform-deploy-pitfalls` | engineering | лицензия не указана | да | `zip:terraform-deploy-pitfalls.zip` | нет | — |
| `test-driven-dev` | engineering | лицензия не указана | да | `zip:test-driven-dev.zip` | нет | — |
| `test-suite-architect` | engineering | лицензия не указана | да | `zip:test-suite-architect.zip` | нет | 2 |
| `video-quality-diff` | engineering | лицензия не указана | да | `zip:video-quality-diff.zip` | нет | 1 |
| `whatsapp-integration` | engineering | лицензия не указана | да | `zip:whatsapp-integration.zip` | нет | — |
| `localization-toolkit` | localization | лицензия не указана | да | `zip:localization-toolkit.zip` | нет | 1 |
| `translation-craft` | localization | лицензия не указана | да | `zip:translation-craft.zip` | нет | — |
| `ad-creative` | marketing | лицензия не указана | да | `zip:ad-creative.zip` | нет | — |
| `churn-prevention` | marketing | лицензия не указана | да | `zip:churn-prevention.zip` | нет | 1 |
| `competitor-analysis` | marketing | лицензия не указана | да | `zip:competitor-analysis.zip` | нет | — |
| `copy-editing` | marketing | лицензия не указана | да | `zip:copy-editing.zip` | нет | — |
| `copywriting` | marketing | лицензия не указана | да | `zip:copywriting.zip` | нет | — |
| `cross-platform-adapter` | marketing | лицензия не указана | да | `zip:cross-platform-adapter.zip` | нет | — |
| `ecom-listing-copywriter` | marketing | лицензия не указана | да | `zip:ecom-listing-copywriter.zip` | нет | — |
| `email-newsletter-builder` | marketing | лицензия не указана | да | `zip:email-newsletter-builder.zip` | нет | 1 |
| `html-mailer-builder` | marketing | лицензия не указана | да | `zip:html-mailer-builder.zip` | нет | 1 |
| `landing-page-scaffold` | marketing | лицензия не указана | да | `zip:landing-page-scaffold.zip` | нет | 1 |
| `pricing-strategy` | marketing | лицензия не указана | да | `zip:pricing-strategy.zip` | нет | 1 |
| `seo-audit` | marketing | лицензия не указана | да | `zip:seo-audit.zip` | нет | — |
| `seo-content-writer` | marketing | лицензия не указана | да | `zip:seo-content-writer.zip` | нет | — |
| `x-thread-crafter` | marketing | лицензия не указана | да | `zip:x-thread-crafter.zip` | нет | — |
| `adhd-assistant` | planning | лицензия не указана | да | `zip:adhd-assistant.zip` | нет | — |
| `cross-examine` | planning | лицензия не указана | да | `zip:cross-examine.zip` | нет | — |
| `investor-pitch-planner` | planning | лицензия не указана | да | `zip:investor-pitch-planner.zip` | нет | — |
| `mock-interview-drill` | planning | лицензия не указана | да | `zip:mock-interview-drill.zip` | нет | — |
| `project-sizing-guide` | planning | лицензия не указана | да | `zip:project-sizing-guide.zip` | нет | 1 |
| `sprint-plan-builder` | planning | лицензия не указана | да | `zip:sprint-plan-builder.zip` | нет | — |
| `story-map-builder` | planning | лицензия не указана | да | `zip:story-map-builder.zip` | нет | 1 |
| `structured-minutes` | planning | лицензия не указана | да | `zip:structured-minutes.zip` | нет | 1 |
| `scholarly-writing-refiner` | documents | происхождение неясно (выкурено вручную, лицензия не указана) | нет | — | нет | — |
| `code-mentor` | engineering | происхождение неясно (выкурено вручную, лицензия не указана) | нет | — | нет | — |
| `secure-code-review` | engineering | происхождение неясно (выкурено вручную, лицензия не указана) | нет | — | нет | — |
| `data-analysis` | analysis | собственный пакет | нет | — | нет | — |
| `research-brief` | analysis | собственный пакет | нет | — | нет | — |
| `academic-writing` | documents | собственный пакет | нет | — | нет | — |
| `answer-formatting` | documents | собственный пакет | нет | — | нет | — |
| `business-correspondence` | documents | собственный пакет | нет | — | нет | — |
| `document-drafting` | documents | собственный пакет | нет | — | нет | — |
| `presentation-outline` | documents | собственный пакет | нет | — | нет | — |
| `product-spec` | documents | собственный пакет | нет | — | нет | — |
| `report-writing` | documents | собственный пакет | нет | — | нет | — |
| `code-explanation` | engineering | собственный пакет | нет | — | нет | — |
| `hitl-irreversible` | engineering | собственный пакет | нет | — | нет | — |
| `memory-os-write` | engineering | собственный пакет | нет | — | нет | — |
| `translation-and-locale` | localization | собственный пакет | нет | — | нет | — |
| `marketing-copy` | marketing | собственный пакет | нет | — | нет | — |
| `meeting-minutes` | planning | собственный пакет | нет | — | нет | — |
| `plan-and-okr` | planning | собственный пакет | нет | — | нет | — |
| `process-doc` | documents | ясная открытая лицензия | да | `zip:process-doc.zip` | нет | — |
| `theme-factory` | documents | ясная открытая лицензия | да | `zip:theme-factory.zip` | нет | — |
| `campaign-plan` | marketing | ясная открытая лицензия | да | `zip:campaign-plan.zip` | нет | — |
| `content-research-writer` | marketing | ясная открытая лицензия | да | `zip:content-research-writer.zip` | нет | — |

## Вопросы владельцу (блокируют решение об удалении)

1. Какие условия у `kimi.ai/skills` для скачанных паков: разрешают ли они перераспространение в составе продукта? Без ответа 61 пак остаётся «лицензия не указана».
2. Приемлемо ли оставить 4 пака с Apache-2.0 **без текста лицензии** в репозитории (сейчас NOTICE нет; Apache-2.0 требует сохранять уведомления)?
3. Для трёх выкуренных паков: назвать upstream URL — иначе их происхождение остаётся неясным независимо от качества правки.
4. Нужен ли `THIRD_PARTY_NOTICES.md`, собираемый из `.kimi-import.json` + подтверждённых лицензий (сейчас такого файла нет)?


## Послесловие 2026-12-07: три пака удалены

Владелец выбрал удаление вместо «помечено, не удалено» для класса «происхождение неясно»
(`code-mentor`, `scholarly-writing-refiner`, `secure-code-review`). Каталог 84 -> **81**.

Новое распределение: 61 «лицензия не указана» + 16 собственных + 4 «ясная открытая» = 81;
«к удалению» 64 -> **61**. Таблицы выше не переписаны — они фиксируют состояние на дату
аудита; читать их следует вместе с этим абзацем.

Исходники всех архивов теперь в репозитории — `skills/procedural/_origin/` (см. следующий
раздел), поэтому три удалённых пака восстановимы из `code-mentor.zip`,
`scholarly-writing-refiner.zip`, `secure-code-review.zip` без обращения к `~/Downloads`.
Ручная нарезка тело/`reference.md` в архивах отсутствует; её придётся повторить, если паки
понадобятся снова.

## Исходные zip: заморожены 2026-12-07

Копии всех архивов, с которых собран каталог, лежат в `skills/procedural/_origin/`
(69 файлов, 1 096 835 байт). Путь исключён из каталога и из гейтов: в нём нет `SKILL.md`,
поэтому он не навык, а улика. `sha256` ниже — от **байтов архива**, не от содержимого:
перепакованный zip с теми же файлами даст другой хеш, и это правильно — здесь фиксируется
именно тот файл, который был у владельца.

**Источник:** `kimi.ai/skills` (по ADR-0036; в самих архивах автор и upstream не указаны).
**Дата скачивания:** колонка `скачан` — mtime файла, а не дата релиза: дату публикации
подтвердить нечем.

**Лицензия публичного релиза подтверждена только у 4 паков** (upstream назван в
провенанс-комментарии пака, текст лицензии не приложен). Для остальных 65 архивов —
и это надо сказать прямо — **лицензия и публичность релиза не подтверждены ничем**:
нет автора, нет upstream-репозитория, нет файла лицензии, нет зафиксированной даты
публикации. Наличие копии в репозитории фиксирует происхождение файла, а не право на
его распространение.

| zip | байт | sha256 | паки из архива | лицензия | скачан |
|---|---|---|---|---|---|
| `ad-creative.zip` | 17480 | `26443167a302abe7c757042920492f119a6d1adc21f763006be984b3b00215a8` | ad-creative | не подтверждена | 2026-12-05 |
| `adhd-assistant.zip` | 6310 | `c6889eba187aa8795cf11139a06926a5860c360479da78ea82b7a80e05369b46` | adhd-assistant | не подтверждена | 2026-12-05 |
| `anki-card-maker.zip` | 6642 | `183401ea2a51083904d671dc263a7ea2aabd4f0aa156a806c561ef4d980e21b5` | anki-card-maker | не подтверждена | 2026-12-05 |
| `api-shape-explorer.zip` | 2433 | `47555f3241a994820e292c8a2cb7b133d9538fbf20054984316f6b3353c5835f` | api-shape-explorer | не подтверждена | 2026-12-05 |
| `campaign-plan.zip` | 9775 | `d19bf7683d8c4f37ad43736e75c10d4c40a7bb78d08ac07e06467d5ec32216b3` | campaign-plan | anthropics, Apache-2.0 (назван в комментарии пака; текст лицензии в паке отсутствует) | 2026-12-05 |
| `chart-image.zip` | 22390 | `8a537af3281321a4a22d6fb81dfae269ac65eca50aa90e714e0746b39092a235` | chart-image | не подтверждена | 2026-12-05 |
| `churn-prevention.zip` | 24975 | `65c640dac458add284b4597cee45f61e234e819a4dd9a2a18c8e78e3c4949bea` | churn-prevention | не подтверждена | 2026-12-05 |
| `cite-style-converter.zip` | 9724 | `5d4cd66a70539848646a7c7555dd63de893d2aaa978b4ffb5bb251ed5b632d82` | cite-style-converter | не подтверждена | 2026-12-05 |
| `code-mentor.zip` | 55865 | `e63bfb2bc778b00116cd3cfeff5086480e0483309087ccb9ea6c3c9620580348` | — | не подтверждена | 2026-12-05 |
| `code-to-diagram.zip` | 7157 | `92a5ca4c5163235cebc4443f315adbd97617be0f5207be44d99ade90ea50ee33` | code-to-diagram | не подтверждена | 2026-12-05 |
| `competitor-analysis.zip` | 18290 | `0ce212049dbd3e5680990e989fcd49ab2ca677afd90cea1a997002594b3520f1` | competitor-analysis | не подтверждена | 2026-12-05 |
| `content-research-writer.zip` | 9834 | `1cde8a21f23e4962be42ec7fbe9070c1800b0af03520294dec8d9c3e0b40eaac` | content-research-writer | ComposioHQ/awesome-claude-skills, Apache-2.0 (назван в комментарии пака) | 2026-12-05 |
| `copy-editing.zip` | 9479 | `0ebdc2f2901409547afef7ae04aef8efa22f492115726cb92d0c0feb1a2b3e4e` | copy-editing | не подтверждена | 2026-12-05 |
| `copywriting.zip` | 10333 | `b06f64540eb7ea3038bf480074e8f51b87d39e9162f43ac277b3d9e2bc487573` | copywriting | не подтверждена | 2026-12-05 |
| `cross-examine.zip` | 1250 | `0378415d3b188c4469550a53a6f1c127664f36cec1f1fa3ad773e441c1138f52` | cross-examine | не подтверждена | 2026-12-05 |
| `cross-platform-adapter.zip` | 6102 | `278f73f1d748762f88ca25a746c4c8cf7fc77312066c8af77c60eed9f0482cb9` | cross-platform-adapter | не подтверждена | 2026-12-05 |
| `cv-tailor.zip` | 6164 | `1f6095a4dcae7c4040866084473af7c0872b7e8195037efb7b2bddf9ab816373` | cv-tailor | не подтверждена | 2026-12-05 |
| `deep-module-refactor.zip` | 4285 | `0dcc3192de5d53a1198304f55d5dd45439c9fa7bec500526288361ad028e3256` | deep-module-refactor | не подтверждена | 2026-12-05 |
| `dev-guide-generator.zip` | 6293 | `88dfc0d388683bf945593403cfc25b70b0b670d834adecc2d7dc546fea59eefe` | dev-guide-generator | не подтверждена | 2026-12-05 |
| `domain-glossary.zip` | 2955 | `dfbf3d990a24edd3665ac0a704757409de38bd278ecfe222c7915556540a39fc` | domain-glossary | не подтверждена | 2026-12-05 |
| `ecom-listing-copywriter.zip` | 9112 | `6b95e4463a22bff413e3c8564ec3e660e817a215170f9a1ad53395b8fe699de6` | ecom-listing-copywriter | не подтверждена | 2026-12-05 |
| `edge-tts.zip` | 13766 | `ec3749d02fc3703578cd4690ae25b73f83ec797171391cd273d58b49fad72952` | edge-tts | не подтверждена | 2026-12-05 |
| `email-newsletter-builder.zip` | 9368 | `6ab5279b593330f722cc3c243842161e2685da72f67a9dfc0040908e7ecec6f4` | email-newsletter-builder | не подтверждена | 2026-12-05 |
| `equity-research.zip` | 243556 | `c065ca4e148d0573fe770dc025f5d1545556f26684314b84c797e190f6d1914b` | equity-research | не подтверждена | 2026-12-05 |
| `financial-statement-analyzer.zip` | 11499 | `774abb7d88ea39f8850e05291b086103274b9fe97febee880d35714cb1a1d084` | financial-statement-analyzer | не подтверждена | 2026-12-05 |
| `fund-risk-compare.zip` | 6698 | `7afd987f602489b3241edef2a41607da596b10afc9420e8095a3b8f723a5b0c2` | fund-risk-compare | не подтверждена | 2026-12-05 |
| `html-mailer-builder.zip` | 10082 | `f52861ce849e348a24431b994103de9788f1177a5b692147609ee3f2dc4063c0` | html-mailer-builder | не подтверждена | 2026-12-05 |
| `humanizer.zip` | 9948 | `7bea540257e34d8a13b1d6e6e5c9aa0f9020a091f5a76a8425c3292191ef5ee8` | humanizer | не подтверждена | 2026-12-05 |
| `investor-pitch-planner.zip` | 6433 | `e61c1658e26fcd7e5e2813bf52dc2d2eca11675668a936071c1495843ce788ef` | investor-pitch-planner | не подтверждена | 2026-12-05 |
| `iso-27001-evidence-collection.zip` | 11734 | `df55dda761679c45023cdeb28937c8b294865631960c0a86afc0d1b2783e5614` | iso-27001-evidence-collection | не подтверждена | 2026-12-05 |
| `keynote-composer.zip` | 6492 | `8b5cf69a7a3e1d62b4de0273d2ca42ebf22ac4873e124ec4c8f6c9e724757bc4` | keynote-composer | не подтверждена | 2026-12-05 |
| `kimi-find-skills.zip` | 1912 | `c25e0ff9b1650f64e25c0d994a513422856d73777e537ef7adc564d654b5156e` | — | не подтверждена | 2026-12-05 |
| `landing-page-scaffold.zip` | 10312 | `e93867e0e089c356506dbeaf89b6a32eba0fb2b7506077db0286999936bc4197` | landing-page-scaffold | не подтверждена | 2026-12-05 |
| `legal-risk-assessment.zip` | 8785 | `5497d30e27dd52d9ae733c045a946a87423365c736d4e16b655101457b01c3ee` | legal-risk-assessment | не подтверждена | 2026-12-05 |
| `localization-toolkit.zip` | 5555 | `a8ed50b149a7f3ddeea6b30395bed9336899b72577c0cc119ee60467a0240b35` | localization-toolkit | не подтверждена | 2026-12-05 |
| `mock-interview-drill.zip` | 4581 | `5f0aa79134fa80d1a4b52b8f335454307a3117de4b07ec0a2e3a5cadb80ffc10` | mock-interview-drill | не подтверждена | 2026-12-05 |
| `podcast-episode-writer.zip` | 6080 | `48c9c8114edbc239f5d5796fcd323279b300bce74737db7fb5db4f53ab4adbaf` | podcast-episode-writer | не подтверждена | 2026-12-05 |
| `pricing-strategy.zip` | 17763 | `045f4c086271e8f9f6959f81b62982caabf946d28724f48f201e187730e8ffa4` | pricing-strategy | не подтверждена | 2026-12-05 |
| `process-doc.zip` | 5310 | `1ac2c2ddea207249c53d4a3ea113d8ef06af30246dc4b14c3f10bbd1ffaac84b` | process-doc | anthropics, Apache-2.0 (назван в комментарии пака; текст лицензии в паке отсутствует) | 2026-12-05 |
| `product-spec-writer.zip` | 5546 | `12d7d8d3bd7bcea2f352d9a37df6ca164eab9b5e9c64e77d4261f0deb3880b21` | product-spec-writer | не подтверждена | 2026-12-05 |
| `professional-email-composer.zip` | 11584 | `3f884b3363e6ea41f0c593bb0a9317a8a39b9385da2c7cf7eb47cc81ec769891` | professional-email-composer | не подтверждена | 2026-12-05 |
| `project-sizing-guide.zip` | 9765 | `769214ab77cd4db307ee4f2389d41945ce5cd74a1f713efb542587eaac394b85` | project-sizing-guide | не подтверждена | 2026-12-05 |
| `regulatory-audit-generator.zip` | 5956 | `2f49b04994a9bf15fd0ad809a375ffd4c18284bb6f7ad29996558cc25e10b10b` | regulatory-audit-generator | не подтверждена | 2026-12-05 |
| `saas-metrics-coach.zip` | 13319 | `ee533d63dca2c2bc77654b6c3b224d07c453c148728bf02124a7fb47dcff4ff8` | saas-metrics-coach | не подтверждена | 2026-12-05 |
| `scholarly-writing-refiner.zip` | 9052 | `496e6a83bf9f8cc6068ea149ddc6b17daa6f5bd37c64ef77b4f2e47cde3e9262` | — | не подтверждена | 2026-12-05 |
| `scientific-problem-selection.zip` | 47974 | `15bdab53b06cc51b8bbaac06ce255028fc2e2148ccdd8911eda1f4b3a801a200` | scientific-problem-selection | не подтверждена | 2026-12-05 |
| `secure-code-review.zip` | 7598 | `b99748a53a9fa389c9a2acddac5a57f8fb3ea82bfea97006b51d863b7147e114` | — | не подтверждена | 2026-12-05 |
| `seo-audit.zip` | 8254 | `6a8a3435fe58a0cfb53b44d1cdae26470fb894ab31927d4a1ee9b495662dacf3` | seo-audit | не подтверждена | 2026-12-05 |
| `seo-content-writer.zip` | 19508 | `d8453e70bac3275a75f9d1ba79cec68ab2971a215bcc844a1c48373d6a01ef48` | seo-content-writer | не подтверждена | 2026-12-05 |
| `sprint-plan-builder.zip` | 5439 | `b1642f220cc2834f8725395271d040aef92a2d89adfb23a047977c8b8f809c71` | sprint-plan-builder | не подтверждена | 2026-12-05 |
| `sql-insight.zip` | 12701 | `eeeb54916a1be6b9c7031d3a6f77b9b83246be323eba59560de98885ce378c8e` | sql-insight | не подтверждена | 2026-12-05 |
| `stock-signal-analyzer.zip` | 8049 | `f1919bf7551dfe0694a6847077deecb77354ddb8a1a155ea7597cef002d2f60c` | stock-signal-analyzer | не подтверждена | 2026-12-05 |
| `story-map-builder.zip` | 8001 | `a7b7f63e9cc5aa52fa2749e790c1147ca21321a25fd775564313972e9f916279` | story-map-builder | не подтверждена | 2026-12-05 |
| `structured-minutes.zip` | 7936 | `a5c9356f10e108d701075612c5a5df945a12b9f2033dcd0979b4a642c6fbdb8b` | structured-minutes | не подтверждена | 2026-12-05 |
| `sun-path.zip` | 15612 | `795fd687f70541e93b704e2869f87bf31b511c1cd9cd6f39f0733f1393168105` | sun-path | не подтверждена | 2026-12-05 |
| `support-response-writer.zip` | 5488 | `805b0927cd9d6c72f28147df9388d6e61f5f9d99d64f4ec07e2a13fdd22671fe` | support-response-writer | не подтверждена | 2026-12-05 |
| `terraform-deploy-pitfalls.zip` | 12137 | `541365cb6d1e5b719010e879df6d655c44801d90d9c5119a4c088fc1a72e1ceb` | terraform-deploy-pitfalls | не подтверждена | 2026-12-05 |
| `test-driven-dev.zip` | 6056 | `8019eec9581d069d8b28e35c4623165cc5e3275988d32c96aadf652272e830ec` | test-driven-dev | не подтверждена | 2026-12-05 |
| `test-suite-architect.zip` | 35697 | `2125ef09395a0af3b7434f75c99813099ced17791dd5bed324c6450373e8bde8` | test-suite-architect | не подтверждена | 2026-12-05 |
| `theme-factory.zip` | 123716 | `6e2a12a7643e0b3574f3cd1399557dd1fceca8159f531b332b65e86e7e95fe83` | theme-factory | anthropics, Apache-2.0 (назван в комментарии пака; текст лицензии в паке отсутствует) | 2026-12-05 |
| `timeline-builder.zip` | 7114 | `09f2ad6d3e355e0936f031ae9e5c3367060ef5b409f8d5428e537e22902ee12d` | timeline-builder | не подтверждена | 2026-12-05 |
| `tos-clause-scanner.zip` | 6221 | `487e739f00f079a78f6838e459d798610b8dff8509b0062a1da7a9fbeca46eef` | tos-clause-scanner | не подтверждена | 2026-12-05 |
| `translation-craft.zip` | 8858 | `cb98128cc3d7b8889d82a584bea71f4c4df267faec7bb3878891ab364ab02310` | translation-craft | не подтверждена | 2026-12-05 |
| `value-investing-scorecard.zip` | 6951 | `50f605f06a1b01ea5a551d3c8652880483c9861b07cb5f60b879d4d0367ba47b` | value-investing-scorecard | не подтверждена | 2026-12-05 |
| `video-quality-diff.zip` | 29988 | `8c1e790125430aeaf0f865edca24cb0e8e2f8b7f02173ae0c257489ea9167822` | video-quality-diff | не подтверждена | 2026-12-05 |
| `weighted-scorer.zip` | 10852 | `80f58da32d22cad945ac2e90f9edc444055a19dec46d954063ec21c709c14788` | weighted-scorer | не подтверждена | 2026-12-05 |
| `whatsapp-integration.zip` | 2910 | `cdba2ac0aead800384dbac1a90594b2cc46d8e1cfd1c040b30ecddb063d3c2ee` | whatsapp-integration | не подтверждена | 2026-12-05 |
| `work-recap-writer.zip` | 3872 | `1d5024c75e6fa3818f6442a602fde29f2be5494c7cb9395062efd593fd8e0c14` | work-recap-writer | не подтверждена | 2026-12-05 |
| `x-thread-crafter.zip` | 3959 | `34d5c363c902b372f466ba1129a6c00d7c00952ad8e2e59dd21f285b388489cd` | x-thread-crafter | не подтверждена | 2026-12-05 |

Удалённые 2026-12-07 паки (`code-mentor`, `scholarly-writing-refiner`, `secure-code-review`)
тоже здесь: архив — единственный способ восстановить их тексты, ручной нарезки
тело/`reference.md` в архивах нет.
