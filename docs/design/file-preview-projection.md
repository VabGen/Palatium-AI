# Предпросмотр вложений как проекция блоков (Kimi parity)

Статус: **Slice A реализован** (2026-12-07), **Slice B реализован** (2026-12-07,
ADR-0040). Канон контракта — код:
`domain/attachments/preview.py`, `domain/ports/document_preview.py`,
`infrastructure/preview/`, `presentation/api/routers/attachments.py`.

## Задача

Правая панель («Все файлы» → файл) должна открывать Word/Excel/CSV/Markdown так же,
как это делает kimi.ai: файл рисуется **в панели**, без скачивания и без второго
рендерера. PDF и картинки уже работают через blob + `PdfConsole`.

Решение владельца (2026-12-07): **server projection** — сервер читает сохранённые
байты и отдаёт типизированные блоки, клиент рисует их существующим `BlockRenderer`.
Sliver `preview_first` — сначала превью, материализация сгенерированных файлов
отдельным срезом.

## Почему не парсер в браузере

`mammoth`/`SheetJS` — вторая схема документа в клиенте: своя типографика, свои
правила таблиц, свой вес бандла. Проекция переиспользует `ContentBlock`, поэтому
Word-файл в панели выглядит ровно как ответ ассистента, а правки рендера
(`TableBlock`, `ListBlock`) применяются к обоим поверхностям сразу.

Проекция — **не** `ContentDocument`: у превью нет семантики ответа (локаль ответа,
`actions`, confidence, review state). Изобретать confidence для файла, который
сервер просто открыл, — ложное утверждение, поэтому контракт отдельный.

## Контракт

```
GET /api/attachments/{attachment_id}/preview  ->  PreviewDocument
```

| Поле | Смысл |
|------|-------|
| `schema_version` | всегда `1` |
| `kind` | `document` \| `sheet` \| `text` — подсказка панели, не другая схема |
| `title` | собственный заголовок файла, если он есть; иначе `null` |
| `blocks` | те же `ContentBlock`, что в ответе (проверяются `validate_content_block`) |
| `notes` | машинные коды того, что проекция **не** показала |

`notes` — закрытый набор: `images_omitted`, `rows_truncated`, `columns_truncated`,
`cells_truncated`, `sheets_truncated`, `blocks_truncated`, `text_truncated`.
Опущенная часть никогда не исчезает молча: код приходит в ответе, а UI переводит
его в строку рядом с превью.

### Коды ошибок (fail-closed)

| Условие | HTTP | Поведение панели |
|---|---|---|
| чужой/несуществующий id | 404 | стандартная ошибка, без oracle на существование |
| тип без проектора (PDF, архивы) | 415 | панель уходит в скачивание |
| тип поддержан, байты нечитаемы (шифр, битый zip) | 422 | панель уходит в скачивание |
| нет `openpyxl` в сборке | 422 | то же; extra ставится через `uv sync --extra attachments` |

Владелец проверяется сервисом **до** чтения байтов; чужой файл отвечает так же,
как отсутствующий (иначе endpoint стал бы existence-oracle).

## Проекторы и ограничения

| Формат | Чем читается | Что переносится |
|---|---|---|
| `.docx` | `python-docx` | заголовки (`Title`/`Heading1..3`), абзацы с `**bold**`/`*italic*`, списки (direct `numPr` + `List Bullet`/`List Number`), таблицы; изображения → `images_omitted` |
| `.xlsx` | `openpyxl`, два прохода (`data_only=False` + `=True`) | лист = `HeadingBlock` + таблица; формула без кэша показывается текстом формулы, а не пустой ячейкой |
| `.csv`/`.tsv` | stdlib `csv`, sniff разделителя `,;\t|` | первая строка — заголовок таблицы |
| `.md` | markdown → блоки | заголовки, списки, таблицы, код |
| `.txt` | декодирование (`utf-8`, cp1251) | абзацы |

Потолки (`infrastructure/preview/_common.py`): `MAX_HEADING_CHARS=500`,
`MAX_PARAGRAPH_CHARS=8000`, `MAX_LIST_ITEM_CHARS=2000`, `MAX_CELL_CHARS=200`,
`MAX_TABLE_COLUMNS=20`, `MAX_TABLE_ROWS=200`, `MAX_SHEETS=5`, `MAX_BLOCKS=300`,
`MAX_TEXT_CHARS=60000`. Каждый потолок имеет свой `note`.

CPU-разбор идёт в `asyncio.to_thread`: `python-docx`/`openpyxl` — синхронные
библиотеки, и чтение большого файла прямо в event loop задержало бы весь API.

`openpyxl` — optional extra, импортируется **лениво** (как в
`infrastructure/parsing/document_parser.py`), иначе ядро перестаёт импортироваться
без extra (гейт `scripts/check_declared_deps.py`).

## Клиент

`FilePreviewPane`:

1. PDF/картинка — прежний путь (presigned GET + `PdfConsole`/`img`);
2. остальное — `fetchAttachmentPreview`; блоки рисует `BlockRenderer`
   (`widgetSurface="pane"`), под ними — строки из `notes`;
3. 415/422 или сетевая ошибка — один fallback на скачивание; если и он не дал
   тикет, показывается `attach.previewUnsupported`;
4. пустая проекция — честный «в файле нечего показать», а не выдуманный абзац;
5. zoom отключён для проекции (блоки пере-верстываются, а не масштабируются),
   download работает через presigned ticket.

Строки — каталог i18n (`attach.previewNote.*`, `attach.previewUnsupported`,
`attach.previewEmpty`) в обоих языках.

## Slice B: файлы треда приходят с сервера

Панель больше не выводит список из `attachmentIds` сообщений. Источник — тот же
сервер, что владеет строками `attachments`:

```
GET /api/attachments?thread_id=...   -> AttachmentListResponse (newest first)
```

- Экспорт ответа (`POST /api/documents/export/{pdf,docx}`) регистрирует байты как
  вложение с `origin="generated"` и `source_task_id` (ADR-0040), поэтому файл виден
  в панели и после перезагрузки, и с любого устройства.
- Клиент (`buildThreadFileList` в `web/src/lib/threadFiles.ts`) ставит впереди чипы
  композера, у которых ещё нет серверной строки, и отбрасывает всё, что сервер не
  отдал как `ready`/`indexed`.
- Неудачное чтение списка — это `null`, а не «файлов нет»: панель деградирует к
  строкам из сообщений, а не пустеет.
- `meta` строки — `EXT SIZE` (`PDF 119 KB`), та же строка, что у чипа загрузки.

## Что осталось (следующие срезы)

Каждый пункт — отдельный PR, порядок не случайный.

| Срез | Что делать | Где шов | Нужно решение |
|---|---|---|---|
| ~~B~~ | ~~Сгенерированный ответ материализуется как вложение с `origin="generated"`; «Все файлы» становится серверным~~ — **сделано**: ADR-0040 | `Attachment`, `attachment_service`, `documents.py` | — |
| C | Нативный XLSX-экспорт (`POST /api/documents/export/xlsx`) и PNG-графики в PDF/DOCX | `presentation/api/routers/documents.py` | нет |
| D | Собирать артефакты sandbox из `/work/out` в `code_execute_tool_ops.py` и регистрировать как вложения треда (`charts/`, `data/`) | ADR 0029 sandbox | политика хранения артефактов |
| E | Группировка «Все файлы» деревом каталогов (сгенерированные сверху, загрузки ниже) | `FilePreviewPane` | нет |

D меняет модель данных и внешние записи — ему нужен ADR до кода.
Ячейка `origin="sandbox"` в ADR-0040 уже зарезервирована, новая миграция не нужна.
