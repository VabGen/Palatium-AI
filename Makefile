# ==============================================================================
# Palatium-AI — единая точка входа.
# palatium-menu
# Кросс-платформенный: Linux, macOS, WSL, Git Bash, Windows (scoop install make).
# ==============================================================================

# ==============================================================================
# 1. применить лимит памяти VM: Quit Docker Desktop (трей) ->
#    wsl --shutdown
# 2. сверить лимит (ожидаемо ≥16 GiB для `make up` с knowledge Infinity; up-full ~22 GiB)
#    docker info --format "{{.MemTotal}}"
# 3. снять остатки проекта + старые orphan-контейнеры
#    make down
#    docker compose --env-file env/.env down --remove-orphans
# 4. поднять ВЕСЬ стек (api + MCP + AV + S3 + memory jobs + knowledge TEI + Langfuse + metrics)
#    make up-full
# 5. проверка
#    make ps
#    make verify
# ==============================================================================

ENV_FILE ?= env/.env
# `?=` alone is not enough: it treats a *defined but empty* environment variable as a
# deliberate override. An exported `ENV_FILE=` then silently drops `--env-file` from every
# recipe, and compose fails on the first `:?` secret with a misleading message. Normalise it.
ifeq ($(strip $(ENV_FILE)),)
ENV_FILE := env/.env
endif

COMPOSE  := docker compose --env-file $(ENV_FILE) --profile docker-mcp --profile docker-api
# ^ профили обязательны: api.depends_on ссылается на mcp-edms/mcp-analytics.

# Every Python entry point goes through uv (025): a bare `python` is not on PATH on a stock
# Windows box, and even where it is, it is not the locked venv. `--no-project` is for the
# stdlib-only helpers under scripts/ — a cold `uv run` re-installs the editable package just to
# print compose flags, which is the same reason dev-up.ps1 pre-syncs once, then passes --no-sync.
UV        ?= uv
PY_HELPER := $(UV) run --no-project python

# Profiles + overlays for the attachment stack, computed by the probe (010): it also
# decides whether `attachments-s3` can be added, from the store image's availability.
# These belong to the *default* launch, not to an extra "full" one — env/.env sets
# ATTACHMENTS_BLOB_BACKEND=minio, and `ensure_bucket()` aborts the API boot when the
# store is missing (application/wiring.py), so a plain `up` without them would crash-loop.
# `=` (recursive, not `:=`) on purpose: uv runs when a recipe uses it, not on `make help`.
# It also stays off the path of `ps`/`logs`/`shell` — `--compose-args` runs `docker manifest
# inspect`, so only the targets that create or recreate api/mcp may expand it. Recreating the
# api container *without* the overlays silently downgrades it to the dev backends from
# env/.env (scanner disabled, filesystem blob), which is pinned by
# tests/unit/test_make_helpers.py::test_every_api_recreating_target_loads_the_attachment_overlays.
FULL_FLAGS = $(shell $(PY_HELPER) scripts/attachments_probe.py --compose-args)

# Метрик-стек (Prometheus/Grafana/Loki/Alertmanager) живёт отдельным оверлеем, а НЕ в
# docker-compose.yml: `--profile observability` в базовом файле = только Langfuse v3.
# До этого `up-full` его не подключал, и Grafana «пропадала» при каждом запуске, хотя
# из проекта ничего не удалялось. Порядок `-f` = порядок слияния: оверлей последним.
OBS_OVERLAY := -f deploy/observability/compose.observability.yml

# No POSIX tools on the critical path: `grep`/`cut`/`tr` are absent from a stock Windows
# PATH, which made this empty and `require-key` refuse `models`/`test-tier` (see make_helpers).
LITELLM_MASTER_KEY ?= $(shell $(PY_HELPER) scripts/make_helpers.py env-get LITELLM_MASTER_KEY --env-file $(ENV_FILE))

.DEFAULT_GOAL := help
.PHONY: help init install up up-full rebuild-app obs-up obs-down down reset ps logs \
        logs-api logs-litellm verify require-key models test-tier validate list-dbs \
        migrate shell swagger litellm-ui attach-build attach-up attach-down \
        attach-s3-up attach-s3-down attach-probe knowledge-embed-up knowledge-embed-down \
        knowledge-embed-smoke perf supply-chain

# ──────────────────────────────────────────────────────────────────────────────
help:  ## Показать эту справку
	@$(PY_HELPER) scripts/make_helpers.py help

# ──────────────────────────────────────────────────────────────────────────────
# Стек
# ──────────────────────────────────────────────────────────────────────────────
init: ## Создать env/.env из шаблона + uv sync
	@$(PY_HELPER) scripts/make_helpers.py init-env --env-file $(ENV_FILE)
	@uv sync --frozen

install: ## uv sync --frozen (dev groups from [tool.uv] default-groups)
	@uv sync --frozen

# `--wait` on the probe, not on compose: `docker compose up --wait` treats the one-shot
# `silo-init` container (creates the buckets, exits 0) as a failure, so it rejected a
# perfectly healthy launch. Readiness is decided by the checks below, which retry only
# what is not answering yet — clamd needs up to 5 min to load its signatures, and
# `make up` used to print "FAIL clamav" for a stack that was working as designed.
up: ## Собрать и запустить всё, КРОМЕ observability (API + MCP + AV + S3 + memory jobs + knowledge TEI + code-execute)
	docker compose --env-file $(ENV_FILE) $(FULL_FLAGS) up -d --build
	@$(PY_HELPER) scripts/attachments_probe.py --mode --full --env-file $(ENV_FILE)
	@$(PY_HELPER) scripts/attachments_probe.py --wait 420 --env-file $(ENV_FILE)
	@echo "✓ http://localhost:8000/docs · knowledge embed http://localhost:8085/health · code-execute on"

# Память проверяется, а не объявляется: помощник сравнивает сумму `mem_limit` из того же
# compose-набора, что пойдёт в `up`, с фактическим размером Docker VM (`docker info`) и
# говорит только когда потолки НЕ влезают. Раньше здесь стоял безусловный `echo` про
# «~7.7 GiB» — он врал на машине с 12 GiB и приучал игнорировать предупреждение.
# Инвариант бюджета: tests/unit/test_container_hardening.py::test_memory_ceilings_fit_inside_the_docker_vm.
up-full: ## Собрать и запустить ВЕСЬ стек: api + MCP + AV + S3 + memory jobs + Langfuse + Prometheus/Grafana/Loki
	@$(PY_HELPER) scripts/make_helpers.py vm-budget --env-file $(ENV_FILE) --compose-args "--profile observability $(FULL_FLAGS) $(OBS_OVERLAY)"
	docker compose --env-file $(ENV_FILE) --profile observability $(FULL_FLAGS) $(OBS_OVERLAY) up -d --build
	@$(PY_HELPER) scripts/attachments_probe.py --mode --full --env-file $(ENV_FILE)
	@$(PY_HELPER) scripts/attachments_probe.py --wait 420 --env-file $(ENV_FILE)
	@echo "✓ API http://localhost:8000/docs · Langfuse http://localhost:3000 · Grafana http://localhost:3001 · Prometheus http://localhost:9090"

# Readiness BEFORE `verify`: a fresh api needs ~60 s (entrypoint alembic + uvicorn
# bootstrap) and `verify` has no retry of its own. Running it first printed
# "API FAIL / LiteLLM FAIL" on a healthy recreate — and because make stops at the first
# non-zero exit, the recipe aborted *before* the probes that do wait could retry. The
# waiting probe is the only step here that can turn a cold start into a truthful verdict.
rebuild-app: ## Пересобрать и перезапустить api + MCP-серверы + memory jobs (инфра не трогается)
	docker compose --env-file $(ENV_FILE) $(FULL_FLAGS) build api mcp-edms mcp-analytics
	docker compose --env-file $(ENV_FILE) $(FULL_FLAGS) up -d --no-deps api mcp-edms mcp-analytics memory-consolidate
	@$(PY_HELPER) scripts/attachments_probe.py --mode --full --env-file $(ENV_FILE)
	@$(PY_HELPER) scripts/attachments_probe.py --skip-s3 --wait 120 --env-file $(ENV_FILE)
	@$(PY_HELPER) scripts/make_helpers.py verify
	@echo "✓ api + mcp-edms + mcp-analytics + memory-consolidate пересобраны и перезапущены"

obs-up: ## Поднять observability: Langfuse v3 + ClickHouse + store + Prometheus/Grafana/Loki
	docker compose --env-file $(ENV_FILE) -f docker-compose.yml $(OBS_OVERLAY) --profile observability up -d minio silo-init clickhouse langfuse-web langfuse-worker prometheus alertmanager grafana loki
	@echo "✓ Langfuse http://localhost:3000 · Grafana http://localhost:3001 · Prometheus http://localhost:9090"

obs-down: ## Остановить observability (store minio не трогаем — он общий с вложениями)
	docker compose --env-file $(ENV_FILE) -f docker-compose.yml $(OBS_OVERLAY) --profile observability stop langfuse-web langfuse-worker clickhouse prometheus alertmanager grafana loki

down: ## Остановить (+ убрать контейнеры observability-оверлея, которых нет в базовом файле)
	$(COMPOSE) down --remove-orphans

reset: ## Остановить + удалить volumes (DESTRUCTIVE)
	$(COMPOSE) down -v --remove-orphans

ps: ## Статус сервисов
	$(COMPOSE) ps

logs: ## Логи всех (Ctrl+C для выхода)
	$(COMPOSE) logs -f

logs-api: ## Логи api
	$(COMPOSE) logs -f api

logs-litellm: ## Логи litellm
	$(COMPOSE) logs -f litellm

# ──────────────────────────────────────────────────────────────────────────────
# Проверки
# ──────────────────────────────────────────────────────────────────────────────
verify: ## Health всех endpoints (exit != 0, если что-то лежит)
	@$(PY_HELPER) scripts/make_helpers.py verify

require-key:
	@$(PY_HELPER) scripts/make_helpers.py require-key LITELLM_MASTER_KEY --env-file $(ENV_FILE)

models: require-key ## Список tier-моделей LiteLLM
	@$(PY_HELPER) scripts/make_helpers.py models --env-file $(ENV_FILE)

test-tier: require-key ## Тестовый запрос через tier-mid
	@$(PY_HELPER) scripts/make_helpers.py chat --model tier-mid --env-file $(ENV_FILE)

validate: ## Валидация docker-compose.yml
	$(COMPOSE) config --quiet && echo "✅ docker-compose.yml валиден"

# Тот же гейт, что в CI-job `supply-chain` (025): собранный runtime-образ, Trivy по fixable
# HIGH/CRITICAL, SBOM CycloneDX в artifacts/. Подпись (`--sign`) — только в CI: keyless
# требует OIDC-identity workflow. `make supply-chain SUPPLY_CHAIN_ARGS=--no-build` переиспользует
# уже собранный образ.
supply-chain: ## Скан образа (Trivy) + SBOM CycloneDX (подпись — только в CI)
	@$(PY_HELPER) scripts/ci_supply_chain.py $(SUPPLY_CHAIN_ARGS)

perf: ## Нагрузочные тесты (slow, вне PR-CI, 080): scaling hot-path + p95 памяти (нужен DATABASE_URL)
	@$(UV) run pytest tests/perf -q -m slow

list-dbs: ## Список БД + расширений Postgres
	$(COMPOSE) exec postgres psql -U postgres -c "\l"
	$(COMPOSE) exec postgres psql -U postgres -d postgres -c "\dx"

migrate: ## Alembic upgrade head
	$(COMPOSE) exec api alembic upgrade head

shell: ## Shell в контейнере api
	$(COMPOSE) exec api sh

# ──────────────────────────────────────────────────────────────────────────────
# Вложения (attachments): AV-движок и S3-хранилище — оба опциональны
# ──────────────────────────────────────────────────────────────────────────────
attach-build: ## Собрать api с extras attachments (minio/pypdf/python-docx)
	$(COMPOSE) build --build-arg WITH_ATTACHMENTS=1 api

attach-up: ## Поднять AV-движок clamd (профиль attachments)
	$(COMPOSE) --profile attachments up -d clamav

attach-down: ## Остановить AV и S3 (данные и volumes сохраняются)
	$(COMPOSE) --profile attachments --profile attachments-s3 stop clamav minio

attach-s3-up: ## Поднять S3-хранилище minio (профиль attachments-s3) + preflight образа
	$(PY_HELPER) scripts/attachments_probe.py --preflight-image --skip-s3 --skip-clamav --skip-api
	$(COMPOSE) --profile attachments-s3 up -d minio

attach-s3-down: ## Остановить S3 (volume palatium_minio_data сохраняется)
	$(COMPOSE) --profile attachments-s3 stop minio

attach-probe: ## Диагностика вложений: API + clamd + S3 (что именно лежит)
	$(PY_HELPER) scripts/attachments_probe.py

# ──────────────────────────────────────────────────────────────────────────────
# Knowledge embeddings (local TEI @1536) — already in `make up`; helpers for ops
# ──────────────────────────────────────────────────────────────────────────────
knowledge-embed-up: ## Поднять/пересоздать только knowledge TEI (уже в make up)
	docker compose --env-file $(ENV_FILE) $(FULL_FLAGS) up -d knowledge-embeddings

knowledge-embed-down: ## Остановить knowledge TEI (volume с весами сохраняется)
	docker compose --env-file $(ENV_FILE) --profile embeddings-local -f docker-compose.yml stop knowledge-embeddings

knowledge-embed-smoke: ## Smoke: /health + embed len==1536 (после первого download HF)
	$(PY_HELPER) scripts/knowledge_embed_smoke.py

# ──────────────────────────────────────────────────────────────────────────────
# UI
# ──────────────────────────────────────────────────────────────────────────────
swagger: ## Открыть Swagger UI
	@$(PY_HELPER) -c "import webbrowser; webbrowser.open('http://localhost:8000/docs')"

litellm-ui: ## Открыть LiteLLM UI
	@$(PY_HELPER) -c "import webbrowser; webbrowser.open('http://localhost:4000/ui')"
