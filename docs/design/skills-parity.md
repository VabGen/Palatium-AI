# Skills surface — parity with Kimi Agent Skills

Status: Stages 1–4 shipped (detail, install state, document → skill draft + save,
per-message skill attachment) plus editing of a personal skill and the raw-source detail
pane. Nothing in the UI is faked before its data exists.

Reference: kimi.ai `/skills` (7 screenshots, 2026-12-05) + open Agent Skills format.
Local mirror `docs/kimi-knowledge/` has no skills page, so the evidence is the captured UI:
catalog page, "added" state after install, card action menu, upload dialog, composer chip,
and the detail dialog with a file tree.

## What Kimi does (observed)

| Area              | Behaviour                                                                                                                                                                                                                                                                                 |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Catalog head      | Title, one-line promise, icon search that expands into a field, scope dropdown ("User skills").                                                                                                                                                                                           |
| Conversion banner | "Convert Office documents to skills" + `Upload`; modal takes DOCX/XLSX/PPTX/PDF (≤3 files, 100 MB each) + a style description, then `Create skill`.                                                                                                                                       |
| Filter rail       | Pills: `Added` first, then topical sections (Featured, Productivity, Finance, Academic, Marketing, Engineering, Creative).                                                                                                                                                                |
| Card              | 44 px area glyph, name, one action pill on the right, meta line `From <author> \| <install count>`, two-line description.                                                                                                                                                                 |
| Install           | `Add` → toast "added" + `Try it` action; card moves into `Added` section and the pill becomes `Use` + `…`.                                                                                                                                                                                |
| Card menu         | `Edit` / `Download` / `Delete` (delete is destructive, red).                                                                                                                                                                                                                              |
| Composer          | An added skill can be attached to the next message — it appears as a chip above the input.                                                                                                                                                                                                |
| Detail dialog     | Wide two-pane: left rail = overview (description + author) and `Files` tree (`SKILL.md`, sibling `.md`, `modules/` folder); right pane = file toolbar (`SKILL.md` + copy + download) and the selected file's **raw text** (frontmatter visible — a file viewer, not an article renderer). |

Implication for the data model: a skill is a **folder**, its body is one file among many,
install state is **per user and persistent**, and author/usage are **server facts**.

## What we have

`skills/procedural/<skill>/SKILL.md` on disk is the single source of truth (ADR-0035);
`GET /api/skills/` lists cards, `GET /api/skills/{name}` returns the level-3 body. The
browser never invents a skill.

| Kimi element              | Us                                                                                   | Decision                                                                                                               |
| ------------------------- | ------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| Card + search + area rail | yes                                                                                  | keep; taxonomy stays ours (`SKILL_CATEGORIES`), no marketplace sections we cannot fill                                 |
| Detail dialog             | body only                                                                            | **Stage 1 (shipped)**: two panes, real file tree, per-file read, copy, download                                        |
| Multi-file skill          | only `reference.md`                                                                  | Stage 1 lists every text file of the folder; the folder already accepts modules on disk                                |
| Install state             | **Stage 2 (this change)**                                                            | per-user opt-out table (`skill_optouts`, FORCE RLS); the card flag and the agent catalog read the same store           |
| Added fan-out             | one section                                                                          | Stage 2: the `Added` rail chip filters the same sections; the catalog is never duplicated                              |
| Author / usage count      | "Palatium skill"                                                                     | we have no community pool, so no "N users" number: inventing one is fabricated data                                    |
| Upload Office → skill     | **Stage 3a (this change)**: DOCX/XLSX/PPTX/PDF/MD → draft folder, preview + download | saving into the catalog is still open: it needs HITL + lock rebuild **and** a per-user storage decision (see Stage 3a) |
| Composer skill chip       | none                                                                                 | Stage 4 — needs a per-message skill selection contract in the turn request                                             |

## Stage 1 — detail parity (shipped here)

Backend:

- `SkillDetail` (card + `files[]`) and `SkillFileContent` in the read port.
- `FilesystemSkillCatalog.get_detail()` lists the folder: hidden files, `*.tmp` and files
  over the reader cap are skipped, `SKILL.md` first, then `reference.md`, then root files,
  then folders.
- `FilesystemSkillCatalog.read_file(name, path)` reads **only a listed path** — membership
  in the listing is the guard, so `..`, absolute paths, lock files and binaries cannot be
  requested at all.
- `GET /api/skills/{name}` now also returns `path` (file the body came from) and `files[]`.
- `GET /api/skills/{name}/files/{path}` returns one listed text file; anything else 404.
- `SkillReference.path` lets the UI mark the row the body actually came from, so the tree
  and the pane cannot disagree.

Frontend:

- Dialog `size="lg"`; rail = overview + file tree; pane = file toolbar + the file's raw
  text (`<pre>`, frontmatter included) in its own scroll (`web/src/components/SkillsPage.tsx`).
- Copy (`navigator.clipboard`) and download (Blob of the **served** body — not a client-side
  reconstruction) act on the selected file.
- `buildSkillTree` (`web/src/lib/skillFiles.ts`) turns flat POSIX paths into the folder
  tree; entry files first, folders after — display logic only.

Not in Stage 1: install/uninstall, "Added" section, usage counts, upload, composer chip.
Each needs a backend fact that does not exist yet; see stages above.

## Stage 2 — install state (shipped here)

The Kimi card is a _toggle_, not decoration: after `Add` the agent must stop offering the
skill after `Delete`, and the two views must agree. That makes the state a routing fact,
not a UI preference, so it lives in Postgres next to the other per-user rows.

Backend:

- `palatium_ai.skill_optouts` (`user_id`, `org_id`, `skill_name`; PK on all three) with
  `ENABLE` + `FORCE ROW LEVEL SECURITY` and the fail-closed predicate from 060. **Absence of
  a row is the default (installed)** — a fresh user needs no rows and day-one behaviour is
  unchanged; only removals are stored (`alembic/versions/s0u1v2w3x4y5_skill_optouts.py`).
- `SkillWorkspacePort` (`domain/skills/workspace.py`) → `PostgresSkillWorkspaceRepository`.
  Reads/removes are scoped by `user_id` (the prompt path knows only the user); `org_id` is
  stored for provenance, so switching workspaces cannot resurrect a removed skill.
- `ContextBuilder._load_key("skill_catalog")` passes the opt-out set into
  `format_catalog(exclude=…)`: a removed skill leaves the prompt, so it cannot be routed.
  This is the "no dead toggle" guarantee — the card and the prompt read one store.
- `GET /api/skills/` adds `installed` per card (one query per page, not per card).
- `PUT /api/skills/{name}/state` `{installed: bool}` validates the name against the catalog
  (404 otherwise: a row for an unloadable name would filter nothing) and is idempotent.

Frontend:

- The `Added` chip is pinned first and **filters** the same sections; the catalog is never a
  second list (no duplicate card when a skill is both added and in its area).
- Card action: `Add` for a removed skill, `Use` + `…` for an installed one. `Use` is the
  _turn_ action, not "open": it pins the skill to the next message and lands on the composer
  (Kimi's chip), with the read-only detail behind the card title. The `…` menu is
  `Открыть` (the detail dialog), `Download` (the served body as `<name>.md`) and
  `Delete` (destructive red).
- The card is patched from the server's answer, never from the click: a rejected write
  cannot leave a card claiming a state the agent does not have (`skills.stateFailed`).
- Escape / outside click closes the menu; the trigger carries `aria-haspopup`/`aria-expanded`.

Deliberate gaps from the screenshot:

- The Kimi toast carries a `Try it` action that pre-attaches the skill to the composer.
  Stage 2 shipped the toast without it (there was no per-message selection yet); Stage 4
  closes the gap: `Попробовать` pins the skill and lands on the composer.
- The pencil is real only where the server accepts the write. A shipped skill is
  product-wide and lives in a read-only image, so its menu says `Открыть`, not `Изменить`;
  a personal skill (`origin === 'user'`) gets the pencil in the dialog title row and the
  `PUT /api/skills/{name}` editor. Editing a shipped skill remains the HITL `skill_manage`
  path (ADR-0035) — not a second silent writer.
- The customization menu no longer carries a `Создать навык` item. It only ever raised
  "user skills are coming later", and a menu entry whose whole behaviour is a toast is a
  dead control next to a real one. Creating a skill stays on the `Документ в навык` path,
  which actually saves a row.
- The detail dialog title row carries the object actions Kimi puts there: `Попробовать`
  (same pin as the card, only when the shell can hold a chip) and `Download` for the file
  on screen. The pane toolbar keeps copy/download for the _selected file_; the title row is
  about the skill as a whole.
- The file tree marks the file _kind_ (`{}` for JSON, `T` for text, a language tag for
  code) instead of drawing one grey sheet per row.
- A card body opens the detail: the title is a real `<button>` (`skills.openNamed`), so the
  whole name is the door for both mouse and keyboard.

Tests: `tests/unit/test_skills_api.py` (flag, PUT, 404, unwired store),
`tests/integration/test_skill_optouts_postgres.py` (round trip, idempotence, FORCE RLS
isolation), `web/tests/unit/skills-page.test.tsx` (add/remove/filter/rollback-on-error).

## Stage 2 fixes — scroll, zoom, menu, marks

Four regressions reported against the Stage 2 page; each one had a cause in the page, not
in the store.

1. **Scrolling and page zoom broke the layout.** The rail parked at a hardcoded
   `top: 128px` while the header measures 124px, leaving a 4px slit that showed cards
   passing underneath; the same constant slid the rail under the header as soon as the
   subtitle wrapped. `SkillsPage` now writes `--market-chrome-h` from a `ResizeObserver` on
   the header and the rail sticks at that value, so the seam is 0px at every zoom and font
   size. The card list moved from `flex: 0 0 calc(50% - 8px)` to
   `repeat(auto-fill, minmax(min(320px, 100%), 1fr))`: 392px cards on the 800px column,
   one full-width card below that instead of a squeezed two-column grid. The detail dialog
   stacks its 216px file tree above the pane under 620px.
2. **Every card menu item except Download looked dead.** The outside-click listener read
   `event.target.closest('.skill-card__cta')`. Inside the widget's shadow root the browser
   retargets `pointerdown` to the host element, so the check answered "outside" for the
   menu's own buttons and the menu unmounted before `click` fired.
3. **The menu drifted away from its card on scroll.** Two causes, both structural:

   - the panel was `position: absolute` inside the card, so it lived in the scroll
     container — it scrolled away with the card and was clipped at the fold;
   - `useAnchoredPanel` re-positioned panels on `window` + capture `scroll`, but `scroll`
     is **not composed**, so a scroller inside the widget's shadow root never reached that
     listener. Every portaled popover in the widget had the same latent bug.

   The card menu now uses the shared `PopoverSurface` (portaled to the overlay layer,
   `position: fixed`, `z-index` above chrome, auto-flip when the viewport runs out), and
   the positioner listens on every ancestor of the anchor — crossing shadow boundaries
   through `ShadowRoot.host` — instead of trusting `window`. Measured on the stand: the
   trigger moved 300px and the panel moved 300px with a constant 6px gap.

4. **The area marks read as smudges.** The glyphs lost their translucent `opacity="0.14"`
   fills and became stroke-only marks, 24px on the 44px tile, one hue per area
   (`--skill-area-*` in `tokens.css`) on a 9% wash of that hue.

`IconFileText` (the document glyph used by the card menu, the file tree, the workbench and
the artifact pane) drew its fold as `M14 3v5.5H21`, i.e. 3px past the sheet's right edge
(`x=18`): a stray horizontal tail outside the outline, the «broken icon» in the report. The
fold is now `M14 3v5.5h4` and lands on the edge.

`Add` still only exists for a skill this user removed: the product ships every skill
installed (absence of an `skill_optouts` row = installed), so the `Added` chip is the
catalog with removals filtered out. Turning the library into an opt-in collection is a
separate product decision — it removes the shipped skills from the agent's prompt until
the user adds them. **Decided 2026-12-05: keep the shipped default.** The library stays a
filter and `Add` is the undo of `Delete`.

## Stage 3a — «Документ в навык»: draft (shipped here)

Kimi's dialog turns uploaded Office files into a skill. The _storage_ half is not open yet:
ADR-0035 requires a HITL `skill_manage` approval plus a `skills-lock.json` rebuild, the API
container is `read_only` with no skills volume, `ALLOW_SELF_AUTHORED_SKILLS` is still `false`
until the CMD4 soak, and `skills/procedural` is **product-wide** — writing one user's upload
there would change the catalog for every tenant. Picking the per-user store (Postgres rows vs
a writable per-user root) is a product decision, so this stage ships the half that every
store needs and that is safe without it: parse the user's bytes into a real skill folder.

Backend:

- `domain/skills/draft.py` is pure composition (no I/O): frontmatter via `yaml.safe_dump`
  (a description with `:` cannot break the header), an English instruction body that points
  at `reference.md`, and the quoted text under per-file headings. Cyrillic descriptions are
  transliterated into a legal id; when nothing usable is left the server asks for a name
  instead of inventing `skill-1`.
- `POST /api/skills/draft` (multipart: `files[]`, `description`, optional `name`) reuses the
  wired `DocumentParserPort` — the same fail-closed reader attachments use. Extension picks
  the media type (a client `Content-Type` is never the routing key), sizes are capped while
  streaming, one unreadable file is reported per file instead of losing the batch, and no
  text at all is a `422`. Without `ATTACHMENTS_ENABLED` the endpoint is `503`.
- `SKILLS_DRAFT_MAX_FILES` (default 3) and `SKILLS_DRAFT_MAX_FILE_BYTES` (default 50 MiB,
  the attachment intake cap) are configuration; `GET /api/skills/` advertises them as
  `draft_limits` together with the extensions this deployment can actually parse, so the
  dialog never promises a format the server rejects.
- `SKILL.md` passes `lint_skill_markdown`; `reference.md` is **not** linted as skill content —
  a quoted document may legitimately contain words the content lint rejects, and it is
  labelled as data, not instructions. Nothing is written to disk.

Frontend:

- `SkillDraftDialog` mirrors the screenshot: dropzone (click or drag), file list with remove,
  style description, optional latin name, `Собрать навык`. Validation is early feedback; the
  server remains the authority.
- The preview has `SKILL.md` / `reference.md` tabs, copy and download, per-source chips
  (`chars · pages`, failures marked) and the warning list. The footer says plainly that this
  is a draft and saving into the catalog is not available yet — no button pretends otherwise.
- The banner `Загрузить` and the `… → Документ в навык` menu item open the dialog only when
  the server advertises a parser; otherwise they keep the honest "coming later" toast.

Tests: `tests/unit/test_skill_draft.py` (slug/transliteration, frontmatter + lint, per-file
failure, reference cap, multipart limits, unsupported type, unwired pipeline) and
`web/tests/unit/skill-draft-dialog.test.tsx` (build + preview tabs, format/size/count rejects,
failed build, per-source error).

## Stage 3b — user-authored skills are stored (shipped here)

The store question from 3a is answered: **Postgres `user_skills` under FORCE RLS**, not a
writable root. The API container stays `read_only` with no skills volume, the shipped
catalog stays product-wide, and a saved skill is private to its author by the same
fail-closed predicate every per-user table uses.

Backend:

- `palatium_ai.user_skills` (`user_id`, `name` PK, `org_id` for provenance, denormalized
  `description`/`version`/`category`, `skill_md`, `reference_md`, timestamps) with
  `ENABLE` + `FORCE ROW LEVEL SECURITY` (`alembic/versions/t1u2v3w4x5y6_user_skills.py`).
- `domain/skills/user_skill.py` is the pure half: the row shape, `build_user_skill_record`
  (frontmatter is the source of the card fields — a request that would rename the skill or
  show a different description than the body is rejected, not silently accepted), the
  closed file set (`SKILL.md`, `reference.md`; `read_user_skill_file` refuses anything
  else), and `merge_skill_summaries`.
- `UserSkillStorePort` → `PostgresUserSkillRepository`; every method binds `user_id` as the
  RLS scope, and a `DELETE` cannot see a foreign row.
- The merge is applied at exactly two readers — `GET /api/skills/` and the agent side
  (`skill_search` / `skill_reference` / prompt catalog). A shipped name wins over a user
  name, and extras are appended in name order so the prompt string is deterministic.
- `POST /api/skills/` saves a draft, `PUT /api/skills/{name}/state {"installed": false}`
  deletes a user skill (a product skill only gets an opt-out row — there is no shipped
  default for a user skill to restore).

Frontend:

- `SkillDraftDialog` gained the save step: the same preview, then `Сохранить в навыки`
  (hidden until the server wires the store). The card appears in the caller's list on the
  next read, marked as own, with `Delete` restoring the truth by deleting the row.

Tests: `tests/unit/test_user_skills_domain.py` (validation, closed file set, merge order),
`tests/unit/test_user_skills_api.py` (save/list/detail/delete/edit, cross-user isolation),
`tests/integration/test_user_skills_postgres.py` (round trip, upsert, FORCE RLS).

### Editing a personal skill (Kimi's pencil)

- `PUT /api/skills/{name}` replaces the body of **the caller's own** row; a shipped or
  foreign name is `404`, because the product catalog is read-only and a foreign row is
  invisible under RLS. `name` is the path, not a body field: the frontmatter must still say
  the same name, so a typo in the editor cannot move the skill out from under a pinned chip.
- `description` is not taken from the request — the frontmatter is the card, and the lint
  runs before the write, so an edit that breaks the content rules is rejected and the row
  stays untouched. `reference_md` omitted keeps the stored reference; `""` removes it.
- `SkillEditorDialog` loads both stored files from the same endpoints the detail pane uses
  (`web/src/components/SkillEditorDialog.tsx`), shows them in tabs, and saves through
  `updateUserSkill`. A reference that failed to load is never sent back as empty — a save of
  the body must not erase it.

## Stage 4 — per-message skill attachment (shipped here)

Kimi attaches an added skill to _the next message_, not to the account. That is a turn
fact, so it travels with the turn request and never becomes a stored preference.

Backend:

- `attached_skills: tuple[SkillName, ...]` on `ClassifyIntentRequest` (≤
  `MAX_ATTACHED_SKILLS` = 3, names validated by the same pattern the catalog uses);
  `classify`, `process`, `process_stream` and `finalize_turn` accept it.
- `turn_attached_skills(names)` is a ContextVar scope around the turn. It is deliberately
  **not** checkpointed: a pin lives for one turn, so a HITL resume cannot replay a chip the
  user already sent, and a new turn starts with nothing pinned.
- `FilesystemSkillCatalog.format_catalog(pinned=…)`: pins are resolved against the
  available non-excluded set (an opted-out skill cannot be revived by a stale chip), placed
  first with a `[pinned]` tag, and keep their full description when the budget compresses
  the rest. `_render_catalog_with_overflow` never drops a pinned line.
- `hydrate_skill_references` loads pinned bodies first, even when the query wording has no
  token overlap with the skill card — otherwise the chip would only decorate the message.

Frontend:

- `Composer` renders attached skills as dismissible chips above the input
  (`.attached-skill-chips`); the `+` menu opens a nested skills panel with the caller's
  installed list, checks the pinned ones, and links to «Все навыки».
- `ChatShell` keeps `attachedSkills`, enforces the 3-skill limit client-side, sends
  `attached_skills` on `POST /api/intents/process` and `/stream`, and clears the chips on
  send — the pin belongs to the message that carried it.
- The added-toast's `Попробовать` (Kimi's "Try it") pins the skill and switches to the
  composer. The rule "append, refuse past three" lives in `web/src/lib/skillPins.ts`, so
  the toast, the `+` menu and the chips cannot disagree about the limit.

Tests: `tests/unit/test_skill_attachment_turn.py` (request validation, ContextVar scope,
`[pinned]` rendering, budget protection, hydration priority, router validation),
`web/tests/unit/composer-skill-pins.test.tsx` (chips, menu toggle, empty state, limit) and
`web/tests/unit/skill-pins.test.ts` / `web/tests/unit/skills-page.test.tsx` (pin rules,
"Попробовать" hands the name to the composer, no dead button without one).

## Where a skill comes from (and when the page changes)

`src/palatium_ai/infrastructure/skills/` is the _scanner_, not the catalog: adding a file
there changes how skills are read, never which skills exist. The data is a folder tree:

| What you edit                                                      | Visible on `/skills` when                                                                                                                                                    |
| ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `skills/procedural/<name>/SKILL.md` (+ `reference.md`, modules)    | after the API process restarts — the index is built once and cached (`FilesystemSkillCatalog._ensure_index`); only `upsert_skill` / `delete_skill` call `invalidate_index()` |
| `SKILLS_ROOTS` (env, OS-pathsep list, default `skills/procedural`) | restart; paths are resolved against the process cwd                                                                                                                          |
| a user skill saved from `Документ в навык` (`user_skills` row)     | on the next `GET /api/skills/` — no restart, because it is read from Postgres per request                                                                                    |
| `skills/procedural/skills-lock.json`                               | never by the read path; it exists for managed writes (`skill_manage`) and `scripts/check_skills_lock.py` reports drift (warn-only, `--strict` to fail)                       |

Inside the compose deployment `skills/` is `COPY`-ed into the image (read-only, no volume),
so editing the host folder is invisible to a running container: rebuild, don't restart:

```bash
docker compose --env-file env/.env --profile docker-mcp --profile docker-api build api
docker compose --env-file env/.env --profile docker-mcp --profile docker-api up -d api
```

A hand-added skill still has to satisfy the template: `frontmatter.name` equal to the folder
name, a description, a `version`, and the body lint (`lint_skill_markdown`). Updating the
lock entry for it is the managed write path's job; until then the drift check prints it.

Also note that the built bundle served at `:8000/ui` cannot mint an identity: `dev-token`
minting is gated on Vite `import.meta.env.DEV`, so a _production_ bundle opened standalone
(home folder, no EDMS host) has no token and every API call fails with the "no EDMS access"
message. Local UI work belongs on `npm run dev` (`http://127.0.0.1:5173/ui/`), which mints a
lab token per browser session; the same bundle works embedded because the host supplies one.

## Invariants

- No skill is invented in the browser: cards, files and bodies come from
  `skills/procedural/**` through the read port (or the caller's own `user_skills` rows).
- The file endpoint cannot read outside the listed set (traversal tests in
  `tests/unit/test_skill_files_api.py`, router tests in `tests/unit/test_skills_api.py`);
  a stored skill's listing is a closed set of two names.
- Copy/download only ever surface the body the server sent; a truncated body says so.
- "Removed" means removed for routing too: the prompt catalog and the card flag read the
  same store, and both per-user tables are FORCE RLS.
- A pin is a per-turn routing hint, not a permission: it cannot un-exclude a removed
  skill, and it does not survive into the next turn.
