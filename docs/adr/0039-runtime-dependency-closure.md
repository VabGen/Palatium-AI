# 0039. Замыкание runtime-зависимостей: module-level импорт в `src/` — только core-зависимость

- **Статус:** accepted
- **Дата:** 2026-12-05
- **Правило-владелец:** [077-quality-gates](../../.cursor/rules/077-quality-gates.mdc), [025-supply-chain-security](../../.cursor/rules/025-supply-chain-security.mdc)
- **Уточняет:** [0018](0018-docx-export-parity.md) §«DOCX-экспорт», [0038](0038-vendored-skill-scripts-lint-scope.md)
  (тот же принцип: гейт не выключается, а заменяется проверяемым)

## Контекст

Образ, собранный дефолтной командой `docker build .`, **падал на старте**:

```
$ uv sync --frozen --no-default-groups          # ровно то, что делает Dockerfile (WITH_ATTACHMENTS=0)
$ python -c "import palatium_ai.main"           # цель CMD: uvicorn palatium_ai.main:app
ModuleNotFoundError: No module named 'docx'
```

Цепочка импорта: `palatium_ai.main` → `presentation/app.py:22` →
`application/bootstrap.py:69` → `infrastructure/export/docx.py:20` (`from docx import
Document`). `python-docx` при этом объявлен **только** в
`[project.optional-dependencies].attachments`, а `Dockerfile` ставит extra лишь при
`WITH_ATTACHMENTS=1` (compose передаёт `${WITH_ATTACHMENTS:-0}`).

Почему дрейф не поймали:

| Механизм | Почему молчал |
|---|---|
| `env/.env` | `WITH_ATTACHMENTS=1` — локальный up всегда собирал extra |
| Dev-venv | extras были установлены вручную (`uv sync --extra attachments`), гейты шли в суперсете |
| `Dockerfile` assert | проверял `import palatium_ai`, то есть пустой `__init__`, а не composition root |
| Тесты | ни один не импортирует `palatium_ai.main`/`application.bootstrap`; парсеры закрыты `importorskip` |
| CI | `uv sync --frozen` (только `dev`) — но упавший импорт некому было вызвать |

Тот же класс дрейфа нашёлся ещё в трёх местах:

1. **`pyyaml`** — module-level в `domain/skills/frontmatter.py:11`,
   `application/orchestration/policy.py:26` (в пути старта через `presentation/app.py:23`) и
   `domain/skills/draft.py:20`; объявлен только в группе `test`. В образе он был
   транзитивом `litellm`/`langchain-core`/`fastmcp → jsonschema-path`.
2. **`python-multipart`** — `presentation/api/routers/skills.py:18` объявляет
   `File/Form/UploadFile`; FastAPI падает **на построении роутера**, если пакета нет. Он
   приходил транзитивно `fastmcp → mcp`.
3. **`Pillow`** — объявлен только в `attachments`, но `fpdf2` (core) зависит от него, а
   `infrastructure/parsing/*` декодирует изображения; держался на транзитиве.

`deepeval` (ленивый импорт в `evals/deepeval_grader.py`) не объявлен нигде — путь
`scripts/run_prompt_eval_gate.py --metrics deepeval` из чистого окружения не запускается.

## Решение

1. `python-docx`, `python-multipart`, `pyyaml`, `pillow` → `[project.dependencies]`;
   `python-docx`/`pillow` убраны из `attachments`, `pyyaml` — из группы `test`.
   `attachments` остаётся про **парсинг** (pypdf, pymupdf, pytesseract, openpyxl,
   argon2-cffi, pycryptodome), а DOCX-**экспорт** — продуктовая функция, не extra.
   `lxml` из `attachments` тоже убран: python-docx (core) требует его, поэтому объявление
   было мёртвым и ложно намекало, что парсинг DOCX опционален; провайдер закреплён в
   `_TRANSITIVE` гейта.
2. **`deepeval` остаётся вне `pyproject`** — пин живёт в `.github/workflows/prompt-evals.yml`
   (`env.DEEPEVAL_VERSION`, ставится `uv pip install` в eval-джобе). Измерено: группа/extra с
   ним форкает единственный `uv.lock` и тянет `click 8.5.0 → 8.3.3`, `rich 15.0.0 → 14.3.4`,
   `huggingface-hub 1.33.0 → 1.16.1` (SDK ограничивает `click<8.4`, `rich<15`). Dev-only
   грейдер не должен двигать образ; правило уже закреплено тестом
   `test_deepeval_is_not_part_of_the_project_lockfile`.
3. **`Dockerfile`** после `uv sync` проверяет не только `import palatium_ai`, но и
   `import palatium_ai.application.bootstrap`. `palatium_ai.main` проверять нельзя: он
   вызывает `get_settings()` на импорте, а на сборке окружения нет.
4. **Новый гейт** `scripts/check_declared_deps.py` (шаг 7b в `ci_quality`):
   - **static**: module-level импорт в `src/` обязан быть прямой core-зависимостью;
     guard (`try/except ImportError`) или ленивый (тело функции) — можно extra/группу;
     импорт без объявления или без маппинга `import → distribution` — находка;
     `TYPE_CHECKING` не считается;
     **feature-контракты** отдельной таблицей: `File/Form/UploadFile` →
     `python-multipart`, `EmailStr` → `email-validator`, `fastapi.templating` → `jinja2`,
     `JWTVerifier` → `pyjwt`. Импорт разрешается, а падает фича — поэтому одних импортов мало;
   - **транзитивные** импорты (`lxml` ← `python-docx`, `pydantic-core` ← `pydantic`)
     разрешены, но провайдер обязан быть core-зависимостью и присутствовать в lean-выборке;
   - **version floor без импорта** (`cryptography` ← authlib) — `_PIN_ONLY`: пин обязан
     остаться в `[project.dependencies]`, «чистка неиспользуемых зависимостей» его не снесёт;
   - **lean**: сверка с `uv export --frozen --no-default-groups` — ровно тем, что ставит
     образ (ловит зависимость, вырезанную environment-маркером);
   - **mcp_servers/** (второй образ): объявление истины — `mcp_servers/Dockerfile`, не
     `pyproject.toml`. Module-level импорт обязан быть в `pip install`, ленивый — можно
     (это деградация `attachment_text.py`), транзитив — только от запиненного провайдера,
     и каждый пин обязан быть либо импортирован, либо записан в `_MCP_RUNTIME_ONLY`.
     Отдельно: каждый импорт `palatium_ai.*` обязан иметь свой `COPY` в образ — платформа
     туда копируется выборочно, и новый `domain/mcp/*` без `COPY` падает на старте;
   - пин тестами `tests/unit/test_declared_deps_gate.py`: гейт обязан **уметь падать**
     на каждом из этих правил.

Гейт проверен на старом `pyproject.toml` (`git show HEAD:pyproject.toml`): 9 находок —
`docx` ×4 (`export/docx.py:20-23`), `yaml` ×4 и `python-multipart` ×1
(`routers/skills.py:18`). Ни одна не осталась после правки. Мутация `mcp_servers/`
(module-level `import pytesseract`) даёт ровно одну находку с указанием пина.

## Рассмотренные альтернативы

- **Оставить `python-docx` в extra и импортировать экспортёр лениво** — отвергнуто:
  `bootstrap` связывает порт экспорта на старте; ленивость перенесла бы падение в первый
  экспорт документа (то есть в пользовательский сценарий) вместо сборки.
- **`WITH_ATTACHMENTS=1` по умолчанию в compose/`Dockerfile`** — отвергнуто: extra тянет
  OCR-стек (tesseract, pymupdf) в каждый образ, включая те, где парсинг не нужен;
  «тощий» образ — осознанный контракт (025).
- **Проверять `import palatium_ai.main` в сборке** — невозможно: `get_settings()` на импорте
  требует env (`POSTGRES_USER/PASSWORD`), которого на сборке нет.
- **Группа `evals` для `deepeval`** — отвергнуто по измерению выше: один lock, значит
  даунгрейд общих транзитивов попадает и в runtime-образ. Цена воспроизводимости ниже, чем
  польза опционального грейдера; пин лежит в `env.DEEPEVAL_VERSION` workflow
  `prompt-evals.yml`, и это уже закреплено тестом.
- **`pip check`/`importlib.metadata`-гейт** — недостаточно: метаданные установленного venv
  ничего не говорят о том, что поставит образ (`--no-default-groups`), а сам «тощий» venv в
  юнит-тестах не собрать без сети.

## Последствия

- Образ со всеми дефолтными аргументами стартует: `bootstrap` импортируется без extras.
  OCR/парсинг PDF/DOCX остаётся за `WITH_ATTACHMENTS=1` (ленивые импорты с внятной ошибкой).
- `uv.lock` изменился только рёбрами корневого пакета (8 строк): версии не двигались —
  проверено `git diff uv.lock` (ни одной строки `-version =`).
- Новый импорт в `src/` теперь требует решения: core, extra или маппинг с обоснованием.
  Забыть нельзя — гейт красный.
- `deepeval` остаётся единственной зависимостью вне lock: пин в `env.DEEPEVAL_VERSION`
  workflow, установка `uv pip install "deepeval==…"` только в eval-джобе. Гейт знает про это
  исключение явно (`_EXTERNAL_OK`), а не молча пропускает импорт.
- `mcp_servers/` покрыт тем же гейтом, но против своего объявления истины — пинов
  `mcp_servers/Dockerfile`. Пин, который ничего не импортирует и не записан как
  runtime-only, тоже находка: ротация пинов не копится молча.
  `edms_adapter/attachment_text.py` деградирует в `ocr_deps_unavailable` /
  `pdf_parser_unavailable` — это разрешённый ленивый путь, а не падение.
- `lxml` больше не объявлен дважды; если python-docx однажды перестанет его требовать,
  гейт покраснеет на `document_parser.py` и заставит принять решение явно.
