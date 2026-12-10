# src/palatium_ai/application/bootstrap.py

"""Инициализация и завершение ресурсов приложения."""

from __future__ import annotations

import asyncio
import contextlib
import json

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from palatium_ai.application.services.attachment_reference_resolver import AttachmentReferenceResolver
from palatium_ai.application.services.attachment_service import AttachmentService
from palatium_ai.application.services.code_execute_service import CodeExecuteService
from palatium_ai.application.services.connector_oauth_service import build_connector_oauth_service
from palatium_ai.application.services.document_export_service import DocumentExportService
from palatium_ai.application.services.feedback_service import FeedbackService
from palatium_ai.application.services.hitl_respond_facade import HitlRespondFacade
from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.kill_switch import KillSwitchService
from palatium_ai.application.services.mailbox_credential_service import build_mailbox_credential_service
from palatium_ai.application.services.memory_clear_service import MemoryClearService
from palatium_ai.application.services.memory_extract_hitl_service import MemoryExtractHitlService
from palatium_ai.application.services.memory_forget_service import MemoryForgetService
from palatium_ai.application.services.memory_op_worker import MemoryOpWorker
from palatium_ai.application.services.memory_promotion import MemoryPromotionService
from palatium_ai.application.services.memory_save_service import MemorySaveService
from palatium_ai.application.services.memory_verify_service import MemoryVerifyService
from palatium_ai.application.services.project_service import ProjectService
from palatium_ai.application.services.retention import retention_windows_from_settings
from palatium_ai.application.services.session_service import SessionService
from palatium_ai.application.services.session_timeline_service import SessionTimelineService
from palatium_ai.application.services.skill_manage_service import SkillManageService
from palatium_ai.application.services.vision_images import VisionImageService
from palatium_ai.application.wiring import (
    AttachmentPorts,
    build_attachment_ports,
    build_attachment_read_service,
    build_attachment_service,
    build_hitl_service,
    build_intent_service,
    warm_mcp_capability_cache,
)
from palatium_ai.core.config.settings import Settings
from palatium_ai.core.logging import logger, setup_logging
from palatium_ai.core.observability import setup_observability
from palatium_ai.domain.code_execute.types import CodeExecuteLimits
from palatium_ai.domain.hitl.cards import HITL_SWEEP_INTERVAL_SECONDS as _HITL_SWEEP_INTERVAL_SECONDS
from palatium_ai.domain.memory.promotion import PromotionThresholds
from palatium_ai.infrastructure.cache.redis import create_redis_client, ensure_redis_connection
from palatium_ai.infrastructure.code_execute.attachment_staging import CodeExecuteAttachmentStager
from palatium_ai.infrastructure.code_execute.denied_runner import DeniedCodeSandboxRunner
from palatium_ai.infrastructure.code_execute.docker_runner import DockerCodeSandboxRunner
from palatium_ai.infrastructure.code_execute.http_runner import HttpCodeSandboxRunner
from palatium_ai.infrastructure.connectors.mailbox_probe import MailboxLoginProbe
from palatium_ai.infrastructure.database.connector_secret_repository import PostgresConnectorSecretRepository
from palatium_ai.infrastructure.database.init_db import (
    ensure_database_and_schema,
)
from palatium_ai.infrastructure.database.message_feedback_repository import PostgresMessageFeedbackRepository
from palatium_ai.infrastructure.database.project_repository import PostgresProjectRepository
from palatium_ai.infrastructure.database.repositories import (
    McpToolCallRepository,
    SessionRepository,
)
from palatium_ai.infrastructure.database.runtime import create_session_factory
from palatium_ai.infrastructure.database.skill_optout_repository import PostgresSkillWorkspaceRepository
from palatium_ai.infrastructure.database.user_connection_repository import PostgresUserConnectionRepository
from palatium_ai.infrastructure.database.user_skill_repository import PostgresUserSkillRepository
from palatium_ai.infrastructure.embeddings.factory import create_embedding_client_for_schema
from palatium_ai.infrastructure.export.docx import ContentDocumentDocxExporter
from palatium_ai.infrastructure.export.pdf import ContentDocumentPdfExporter
from palatium_ai.infrastructure.export.xlsx import ContentDocumentXlsxExporter
from palatium_ai.infrastructure.graph.factory import build_graph_ports
from palatium_ai.infrastructure.knowledge.postgres_knowledge_port import PostgresKnowledgePort
from palatium_ai.infrastructure.llm.shared_transport import aclose_shared_client_sessions
from palatium_ai.infrastructure.mcp.consul_source import ConsulMCPSource
from palatium_ai.infrastructure.mcp.platform_tool_handler import PlatformToolHandler
from palatium_ai.infrastructure.mcp.registry import MCPRegistry
from palatium_ai.infrastructure.memory.checkpointer import (
    CheckpointerHandle,
    create_checkpointer,
    ensure_psycopg_compatible_loop,
)
from palatium_ai.infrastructure.memory.dialog_turn_store import PostgresDialogTurnStore
from palatium_ai.infrastructure.memory.embedding_rerank import EmbeddingRerankMemoryPort
from palatium_ai.infrastructure.memory.graphiti_adapter import GraphitiMemoryPort, GraphitiSdkTransport
from palatium_ai.infrastructure.memory.mem0_adapter import Mem0HttpTransport, Mem0MemoryPort
from palatium_ai.infrastructure.memory.memory_op_queue import PostgresMemoryOpQueue
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort
from palatium_ai.infrastructure.security.oauth_state_store import RedisOAuthStateStore
from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore
from palatium_ai.infrastructure.vision.blob_image_source import BlobVisionImageSource
from palatium_ai.infrastructure.web.factory import build_web_search_port

# 050: narrow the previously generic ``except Exception`` — embedding wiring is optional,
# but KeyboardInterrupt/SystemExit/MemoryError must never be swallowed.
_EMBEDDING_WIRING_ERRORS: tuple[type[Exception], ...] = (
    ValueError,
    RuntimeError,
    ImportError,
    AttributeError,
    KeyError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from redis.asyncio import Redis
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from palatium_ai.application.services.attachment_read_service import AttachmentReadService
    from palatium_ai.application.services.connector_oauth_service import ConnectorOAuthService
    from palatium_ai.application.services.document_ingest_service import DocumentIngestService
    from palatium_ai.application.services.intent_service import IntentService
    from palatium_ai.application.services.mailbox_credential_service import MailboxCredentialService
    from palatium_ai.application.services.mcp_capabilities import MCPCapabilityIndex
    from palatium_ai.application.services.memory_extract import MemoryExtractService
    from palatium_ai.domain.graph.port import GraphPort
    from palatium_ai.domain.graph.write_port import GraphWritePort
    from palatium_ai.domain.integrations.connection import ConnectorSecretStorePort, PluginConnectionStorePort
    from palatium_ai.domain.knowledge.port import KnowledgePort
    from palatium_ai.domain.memory.ports import DialogTurnStore, MemoryPort
    from palatium_ai.domain.skills.port import SkillCatalogPort
    from palatium_ai.domain.skills.user_skill import UserSkillStorePort
    from palatium_ai.domain.skills.workspace import SkillWorkspacePort
    from palatium_ai.domain.web.port import WebSearchPort
    from palatium_ai.infrastructure.graph.factory import GraphPorts


@dataclass(frozen=True)
class AppResources:
    """Ресурсы, инициализируемые при старте приложения."""

    settings: Settings
    mcp_registry: MCPRegistry
    intent_service: IntentService
    session_service: SessionService
    hitl_service: HitlService
    kill_switch: KillSwitchService
    db_engine: AsyncEngine
    mcp_tool_call_repository: McpToolCallRepository
    redis_client: Redis
    dialog_turn_store: DialogTurnStore | None = None
    memory_port: MemoryPort | None = None
    memory_extract: MemoryExtractService | None = None
    document_ingest_service: DocumentIngestService | None = None
    memory_save_service: MemorySaveService | None = None
    memory_forget_service: MemoryForgetService | None = None
    memory_verify_service: MemoryVerifyService | None = None
    memory_clear_service: MemoryClearService | None = None
    memory_op_worker: MemoryOpWorker | None = None
    skill_manage_service: SkillManageService | None = None
    #: Read-only procedural catalog (`skills/procedural`). Owned by the intent service for
    #: JIT context; exposed here so the Skills surface reads the same index instead of a
    #: second scan (and so the UI can never show a skill the agent cannot load).
    skill_catalog: SkillCatalogPort | None = None
    skill_workspace: SkillWorkspacePort | None = None
    #: The caller's own skills (stage 3b): rows in Postgres, merged by the API and prompt.
    user_skill_store: UserSkillStorePort | None = None
    #: Per-user connector links (ADR-0043 S4.0 read; S4.1 writes after OAuth consent).
    plugin_connection_store: PluginConnectionStorePort | None = None
    #: Encrypted connector tokens, addressed by ``PluginConnection.secret_ref`` (S4.1).
    connector_secret_store: ConnectorSecretStorePort | None = None
    #: OAuth authorize/callback/disconnect; ``None`` when the deployment cannot run it.
    connector_oauth_service: ConnectorOAuthService | None = None
    #: IMAP/SMTP account form: validate → live probe → encrypt → connection (S4.3).
    mailbox_credential_service: MailboxCredentialService | None = None
    memory_extract_hitl_service: MemoryExtractHitlService | None = None
    code_execute_service: CodeExecuteService | None = None
    checkpointer_handle: CheckpointerHandle | None = None
    background_tasks: tuple[asyncio.Task[None], ...] = field(default_factory=tuple)
    document_export_service: DocumentExportService = field(
        default_factory=lambda: DocumentExportService(
            ContentDocumentPdfExporter(),
            ContentDocumentDocxExporter(),
            ContentDocumentXlsxExporter(),
        ),
    )
    session_timeline_service: SessionTimelineService | None = None
    hitl_respond_facade: HitlRespondFacade | None = None
    graph_port: GraphPort | None = None
    graph_write_port: GraphWritePort | None = None
    graph_ports: GraphPorts | None = None
    web_search_port: WebSearchPort | None = None
    attachment_ports: AttachmentPorts | None = None
    attachment_service: AttachmentService | None = None
    vision_images: VisionImageService | None = None
    feedback_service: FeedbackService | None = None
    project_service: ProjectService | None = None
    sed_bearer_store: SedBearerStore | None = None

    # Legacy aliases (prefer memory_extract*).
    @property
    def consolidation(self) -> MemoryExtractService | None:
        return self.memory_extract

    @property
    def memory_consolidate_service(self) -> MemoryExtractHitlService | None:
        return self.memory_extract_hitl_service


async def load_mcp_servers_from_json_file(file_path: str) -> dict[str, str]:
    """Асинхронно загружает словарь серверов из JSON-файла."""
    path = Path(file_path)
    # ASYNC240: Path.exists() — блокирующий stat; не держим event loop (080, 050).
    exists = await asyncio.to_thread(path.exists)
    if not exists:
        logger.warning("MCP servers file not found", path=str(path))
        return {}
    try:
        content = await asyncio.to_thread(path.read_text, encoding="utf-8")
        data = json.loads(content)
        if not isinstance(data, dict):
            logger.warning("MCP servers file must contain a dict", path=str(path))
            return {}
        return {str(key): str(value) for key, value in data.items()}
    except (OSError, ValueError, TypeError) as exc:
        logger.error("Failed to load MCP servers from file", path=str(path), error=str(exc))
        return {}


def _build_memory_port(settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> MemoryPort:
    """Select MemoryPort backend (postgres | mem0 | graphiti) + optional rerank."""
    backend = settings.memory.backend
    if backend == "mem0":
        mem0_key = settings.memory.mem0_api_key.get_secret_value() if settings.memory.mem0_api_key is not None else ""
        port: MemoryPort = Mem0MemoryPort(
            Mem0HttpTransport(
                api_key=mem0_key,
                host=settings.memory.mem0_host,
                timeout_seconds=settings.memory.mem0_timeout_seconds,
            )
        )
        logger.info("MemoryPort: Mem0 Platform", host=settings.memory.mem0_host)
    elif backend == "graphiti":
        neo4j_password = (
            settings.memory.graphiti_neo4j_password.get_secret_value()
            if settings.memory.graphiti_neo4j_password is not None
            else ""
        )
        port = GraphitiMemoryPort(
            GraphitiSdkTransport(
                uri=settings.memory.graphiti_neo4j_uri,
                user=settings.memory.graphiti_neo4j_user,
                password=neo4j_password,
            )
        )
        logger.info("MemoryPort: Graphiti", uri=settings.memory.graphiti_neo4j_uri)
    else:
        embedding_client = None
        try:
            embedding_client = create_embedding_client_for_schema(settings, "memory")
        except _EMBEDDING_WIRING_ERRORS as exc:
            logger.warning("Memory embeddings disabled", error=str(exc))
        port = PostgresMemoryPort(
            session_factory,
            embeddings=embedding_client,
            retention_windows=retention_windows_from_settings(settings),
            hybrid_fusion=settings.memory.hybrid_fusion,
            rrf_k=settings.memory.rrf_k,
            half_life_days=settings.memory.importance_half_life_days,
        )
        logger.info(
            "MemoryPort: Postgres memory.entries",
            vector_search=embedding_client is not None,
        )

    if settings.memory.embedding_rerank and backend == "postgres":
        try:
            rerank_client = create_embedding_client_for_schema(settings, "memory")
            if rerank_client is None:
                raise RuntimeError("no memory-dim embedding provider for rerank")
            port = EmbeddingRerankMemoryPort(port, rerank_client)
            logger.info("MemoryPort: Postgres + embedding rerank")
        except _EMBEDDING_WIRING_ERRORS as exc:
            logger.warning("Memory embedding rerank disabled", error=str(exc))
    elif settings.memory.embedding_rerank:
        logger.info("MEMORY_EMBEDDING_RERANK ignored for non-postgres backend", backend=backend)

    if settings.memory.cross_encoder_rerank:
        from palatium_ai.infrastructure.memory.cross_encoder_rerank import CrossEncoderRerankMemoryPort
        from palatium_ai.infrastructure.memory.stub_cross_encoder import TokenOverlapCrossEncoder

        port = CrossEncoderRerankMemoryPort(port, TokenOverlapCrossEncoder())
        logger.info("MemoryPort: cross-encoder rerank enabled (M8)")
    return port


def _build_knowledge_port(settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> KnowledgePort:
    """KnowledgePort for platform.ingest_document (postgres or in-memory fallback)."""
    embedding_client = None
    try:
        embedding_client = create_embedding_client_for_schema(settings, "knowledge")
    except _EMBEDDING_WIRING_ERRORS as exc:
        logger.warning("Knowledge embeddings disabled", error=str(exc))
    port: KnowledgePort = PostgresKnowledgePort(
        session_factory,
        embeddings=embedding_client,  # embeddings опционален намеренно (017)
        hybrid_fusion=settings.knowledge.hybrid_fusion,
        rrf_k=settings.knowledge.rrf_k,
    )
    if settings.knowledge.embedding_rerank and embedding_client is not None:
        from palatium_ai.infrastructure.knowledge.embedding_rerank import EmbeddingRerankKnowledgePort

        port = EmbeddingRerankKnowledgePort(
            port,
            embedding_client,
            overfetch=settings.knowledge.embedding_rerank_overfetch,
        )
        logger.info(
            "KnowledgePort: embedding rerank enabled",
            overfetch=settings.knowledge.embedding_rerank_overfetch,
        )
    elif settings.knowledge.embedding_rerank:
        logger.warning("KNOWLEDGE_EMBEDDING_RERANK ignored: no knowledge embedding client")
    return port


def _build_code_sandbox_runner(
    settings: Settings,
) -> DeniedCodeSandboxRunner | DockerCodeSandboxRunner | HttpCodeSandboxRunner:
    """Fail-closed when disabled; remote URL preferred over in-process Docker (ADR 0029)."""
    if not settings.code_execute.enabled:
        return DeniedCodeSandboxRunner()
    runner_url = settings.code_execute.runner_url.strip()
    if runner_url:
        return HttpCodeSandboxRunner(base_url=runner_url)
    return DockerCodeSandboxRunner()


def _wire_platform_handler(
    mcp_registry: MCPRegistry,
    knowledge_port: KnowledgePort,
    memory_port: MemoryPort | None = None,
    consolidation: object | None = None,
    *,
    graph_port: GraphPort,
    graph_write: GraphWritePort | None = None,
    web_search_port: WebSearchPort,
    skill_catalog: object | None = None,
    user_skill_store: object | None = None,
    skill_reference_max_chars: int = 12_000,
    attachment_read: object | None = None,
    skills_self_authored_enabled: bool = False,
    code_runner: object | None = None,
    code_attachment_stager: object | None = None,
) -> None:
    """Wire the platform handler."""
    # Track B: platform is always-on Host-local capability (no MCP_SERVERS URL required).
    mcp_registry.register_local_handler(
        "platform",
        PlatformToolHandler(
            knowledge_port=knowledge_port,
            memory_port=memory_port,
            consolidation=consolidation,  # type: ignore[arg-type]  # object|None → Protocol (017)
            graph_port=graph_port,
            graph_write=graph_write,
            web_search_port=web_search_port,
            skill_catalog=skill_catalog,  # type: ignore[arg-type]  # object|None → Protocol (017)
            user_skill_store=user_skill_store,  # type: ignore[arg-type]  # object|None → Protocol (017)
            skill_reference_max_chars=skill_reference_max_chars,
            attachment_read=attachment_read,  # type: ignore[arg-type]  # object|None → Protocol (017)
            skills_self_authored_enabled=skills_self_authored_enabled,
            code_runner=code_runner,  # type: ignore[arg-type]  # object|None → Protocol (017)
            code_attachment_stager=code_attachment_stager,  # type: ignore[arg-type]
        ),
    )
    logger.info("Platform MCP: local knowledge+memory+graph+web+skills+attachments+code_execute handler registered")


def _resolve_mcp_source(
    settings: Settings,
) -> tuple[ConsulMCPSource | None, Callable[[], Awaitable[dict[str, str]]] | None]:
    """Pick Consul / file / static MCP discovery; returns (watch_source, fetcher)."""
    if settings.mcp.consul_url:
        source = ConsulMCPSource(settings.mcp)
        logger.info("MCP source: Consul", url=settings.mcp.consul_url)
        return source, source.fetch
    if settings.mcp.servers_file:
        path = settings.mcp.servers_file

        async def fetcher_from_file() -> dict[str, str]:
            return await load_mcp_servers_from_json_file(path)

        logger.info("MCP source: file", path=path)
        return None, fetcher_from_file
    logger.info("MCP source: static (env)")
    return None, None


def _hitl_signing_secret(settings: Settings) -> str:
    """HMAC secret for HITL cards; derived local key only when JWT secret is unset (dev)."""
    hitl_signing = settings.security.optional_hitl_hmac_secret()
    if hitl_signing is not None:
        return hitl_signing
    # Dev without JWT: still bind HITL actions; never empty.
    logger.warning("HITL signing secret falling back to derived local key")
    return f"dev-hitl-{settings.app.name}-local-only"


@dataclass(frozen=True)
class _AttachmentRuntime:
    """Attachment + vision stack when blob ports are available."""

    service: AttachmentService | None = None
    read_service: AttachmentReadService | None = None
    file_reference_resolver: AttachmentReferenceResolver | None = None
    vision_image_source: BlobVisionImageSource | None = None
    vision_images: VisionImageService | None = None


def _build_attachment_runtime(
    settings: Settings,
    attachment_ports: AttachmentPorts | None,
    *,
    hitl_service: HitlService,
    mcp_registry: MCPRegistry,
    redis_client: Redis,
    mcp_tool_call_repository: McpToolCallRepository,
) -> _AttachmentRuntime:
    """Wire attachment services + vision sources; empty when ports are unset."""
    if attachment_ports is None:
        return _AttachmentRuntime()
    service = build_attachment_service(
        settings,
        attachment_ports,
        hitl_service=hitl_service,
        mcp_registry=mcp_registry,
        redis_client=redis_client,
        mcp_tool_call_repository=mcp_tool_call_repository,
    )
    read_service = build_attachment_read_service(settings, attachment_ports)
    # Same repository the read path uses: the registry of what this thread holds
    # is single-sourced, not a second store (050).
    file_reference_resolver = AttachmentReferenceResolver(
        repository=attachment_ports.repository,
        blob_store=attachment_ports.blob_store,
    )
    # ADR 0007: image parts are references; the blob store owns the bytes, so the
    # LLM adapter gets a source, not a copy of an upload. Built only when a vision
    # alias is configured — otherwise an image call stays a typed refusal.
    vision_image_source = BlobVisionImageSource(
        attachment_ports.blob_store,
        max_image_bytes=settings.llm.vision_max_image_bytes,
    )
    vision_images = VisionImageService(
        attachment_ports.blob_store,
        vision_model=settings.llm.resolved_vision_model,
        max_image_bytes=settings.llm.vision_max_image_bytes,
        max_images=settings.llm.vision_max_images,
        allow_pii_images=settings.llm.allow_pii_images,
    )
    if settings.llm.vision_configured:
        logger.info("Vision route enabled", model=settings.llm.vision_model)
    else:
        logger.info("Vision route disabled (LLM_VISION_MODEL is empty)")
    return _AttachmentRuntime(
        service=service,
        read_service=read_service,
        file_reference_resolver=file_reference_resolver,
        vision_image_source=vision_image_source,
        vision_images=vision_images,
    )


def _build_memory_op_runtime(
    settings: Settings,
    *,
    memory_port: MemoryPort | None,
    graph_write: GraphWritePort | None,
    hitl_service: HitlService,
    memory_op_queue: PostgresMemoryOpQueue,
    redis_client: Redis,
    session_service: SessionService | None = None,
) -> tuple[MemoryClearService | None, MemoryOpWorker | None]:
    """Clear-HITL + promote worker when medium memory and graph write are both live."""
    if memory_port is None or graph_write is None:
        return None, None
    clear_service = MemoryClearService(
        hitl_service=hitl_service,
        memory_port=memory_port,
        memory_op_queue=memory_op_queue,
        redis_client=redis_client,
        # Names the user's threads so the approved clear also erases the thread tier
        # (and the scratchpad inside it) — P1-1 option (a), no schema change.
        session_service=session_service,
    )
    worker: MemoryOpWorker | None = None
    if getattr(memory_port, "claim_promotion", None) is not None:
        worker = MemoryOpWorker(
            queue=memory_op_queue,
            memory_port=memory_port,
            graph_write=graph_write,
            promotion=MemoryPromotionService(
                memory=memory_port,  # type: ignore[arg-type]
                graph_write=graph_write,
                thresholds=PromotionThresholds(
                    min_access_frequency=settings.memory.promote_min_access_frequency,
                    min_importance=settings.memory.promote_min_importance,
                ),
                xmemory_decouple=settings.memory.xmemory_decouple,
                bayesian_trust=settings.memory.bayesian_trust,
                origin_ceiling=settings.memory.origin_ceiling,
            ),
            promote_fast_min_score=settings.memory.promote_fast_min_score,
        )
    return clear_service, worker


def _schedule_startup_workers(
    background_tasks: list[asyncio.Task[None]],
    *,
    capability_index: MCPCapabilityIndex,
    hitl_service: HitlService,
    memory_extract: MemoryExtractService | None,
    memory_op_worker: MemoryOpWorker | None,
) -> None:
    """Register non-blocking warmers / sweep / extract / promote loops."""
    background_tasks.append(
        asyncio.create_task(
            warm_mcp_capability_cache(capability_index),
            name="mcp-capability-warm",
        )
    )
    logger.info("MCP capability cache warm scheduled")
    background_tasks.append(
        asyncio.create_task(
            _hitl_sweep_loop(hitl_service),
            name="hitl-ttl-sweep",
        )
    )
    logger.info("HITL TTL sweep started", interval_seconds=_HITL_SWEEP_INTERVAL_SECONDS)
    if memory_extract is not None:
        background_tasks.append(
            asyncio.create_task(
                memory_extract.run_worker(),
                name="memory-extract",
            )
        )
        logger.info("Memory extract worker started")
    if memory_op_worker is not None:
        background_tasks.append(
            asyncio.create_task(
                memory_op_worker.run(),
                name="memory-ops",
            )
        )
        logger.info("Memory op worker started")


async def startup(settings: Settings) -> AppResources:
    """Инициализирует логирование, БД, Redis и MCP-реестр."""
    ensure_psycopg_compatible_loop()
    setup_logging(settings)
    setup_observability(settings)
    # FinOps: register tier price cards before any LLM client is built (Phase 3).
    from palatium_ai.core.finops.pricing import register_tier_costs

    register_tier_costs()
    # ADR 0028 / B: surface a no-op selective-mid enablement (same gateway upstream).
    from palatium_ai.application.orchestration.writer_tier_guard import warn_if_writer_tier_noop

    warn_if_writer_tier_noop()
    # `environment` уже добавляется в контекстvars в `setup_logging`, поэтому не дублируем поле `env`.
    logger.info(f"{settings.app.name} starting...")

    try:
        await asyncio.wait_for(ensure_database_and_schema(settings), timeout=settings.db.startup_timeout_seconds)
    except TimeoutError as exc:
        raise RuntimeError(f"Database init did not finish within {settings.db.startup_timeout_seconds:g}s") from exc
    await ensure_redis_connection(settings)
    redis_client = await create_redis_client(settings)
    await redis_client.ping()
    logger.info("Database and Redis connections established")

    source, fetcher = _resolve_mcp_source(settings)
    mcp_registry = MCPRegistry(settings=settings, source_fetcher=fetcher)
    await mcp_registry.initialize()
    logger.info("MCP registry initialized", servers_count=len(mcp_registry.list_servers()))

    db_engine, session_factory = create_session_factory(settings)
    knowledge_port = _build_knowledge_port(settings, session_factory)

    background_tasks: list[asyncio.Task[None]] = []
    if source is not None:
        background_tasks.append(asyncio.create_task(source.watch(mcp_registry.reload)))
        logger.info("MCP watch started")

    session_repository = SessionRepository(session_factory)
    mcp_tool_call_repository = McpToolCallRepository(session_factory)
    session_service = SessionService(session_repository)
    project_service = ProjectService(
        PostgresProjectRepository(session_factory),
        session_service=session_service,
    )
    skill_workspace = PostgresSkillWorkspaceRepository(session_factory)
    # Stage 3b: a user's own skills live in Postgres under FORCE RLS (read-only image).
    user_skill_store = PostgresUserSkillRepository(session_factory)
    # ADR-0043 S4.0/S4.1: per-user connector links + encrypted tokens behind OAuth.
    plugin_connection_store = PostgresUserConnectionRepository(session_factory)
    connector_secret_store = PostgresConnectorSecretRepository(session_factory)
    connector_oauth_service = build_connector_oauth_service(
        settings.connectors,
        connections=plugin_connection_store,
        secrets=connector_secret_store,
        states=RedisOAuthStateStore(
            redis_client,
            ttl_seconds=settings.connectors.oauth_state_ttl_seconds,
        ),
    )
    # ADR-0043 S4.3: mailbox credentials are validated by a live login before they are
    # sealed. Same key material and same store as OAuth tokens — one address per user.
    mailbox_credential_service = build_mailbox_credential_service(
        settings.connectors,
        connections=plugin_connection_store,
        secrets=connector_secret_store,
        probe=MailboxLoginProbe(),
    )
    hitl_signing = _hitl_signing_secret(settings)
    hitl_service = build_hitl_service(
        redis_client=redis_client,
        signing_secret=hitl_signing,
        manager_roles=settings.security.manager_role_set,
        require_shared_store=settings.app.environment in {"staging", "production"},
        step_up_required=settings.security.effective_hitl_step_up_required(settings.app.environment),
        security=settings.security,
    )
    kill_switch = KillSwitchService(redis_client=redis_client)
    dialog_turn_store = PostgresDialogTurnStore(session_factory)
    memory_port = _build_memory_port(settings, session_factory)
    feedback_service = FeedbackService(PostgresMessageFeedbackRepository(session_factory))
    checkpointer_handle = await create_checkpointer(settings)
    graph_ports = build_graph_ports(settings)
    await _ensure_neo4j_memory_schema(graph_ports)
    attachment_ports = await build_attachment_ports(settings, session_factory)
    attachments = _build_attachment_runtime(
        settings,
        attachment_ports,
        hitl_service=hitl_service,
        mcp_registry=mcp_registry,
        redis_client=redis_client,
        mcp_tool_call_repository=mcp_tool_call_repository,
    )
    memory_op_queue = PostgresMemoryOpQueue(session_factory)
    document_export_service = DocumentExportService(
        ContentDocumentPdfExporter(),
        ContentDocumentDocxExporter(),
        ContentDocumentXlsxExporter(),
    )
    (
        intent_service,
        memory_extract,
        capability_index,
        document_ingest_service,
        memory_save_service,
        memory_forget_service,
        memory_verify_service,
        skill_catalog,
    ) = build_intent_service(
        settings,
        mcp_registry,
        session_service=session_service,
        mcp_tool_call_repository=mcp_tool_call_repository,
        hitl_service=hitl_service,
        kill_switch=kill_switch,
        redis_client=redis_client,
        session_factory=session_factory,
        dialog_turn_store=dialog_turn_store,
        memory_port=memory_port,
        checkpointer=checkpointer_handle.saver,
        graph_write=graph_ports.write,
        attachment_service=attachments.service,
        file_reference_resolver=attachments.file_reference_resolver,
        vision_image_source=attachments.vision_image_source,
        vision_images=attachments.vision_images,
        memory_op_queue=memory_op_queue,
        skill_workspace=skill_workspace,
        user_skill_store=user_skill_store,
        document_export_service=document_export_service,
        # ADR-0043 S4.4: гейт инструментов коннекторов читает связи пользователя.
        plugin_connection_store=plugin_connection_store,
    )
    if attachments.service is not None and document_ingest_service is not None:
        attachments.service.bind_document_ingest(document_ingest_service)
    hitl_service.bind_deny_resume(intent_service)
    hitl_service.bind_session_service(session_service)
    graph_port = graph_ports.query
    web_search_port = build_web_search_port(settings)
    code_runner = _build_code_sandbox_runner(settings)
    code_attachment_stager: CodeExecuteAttachmentStager | None = None
    if attachment_ports is not None:
        code_attachment_stager = CodeExecuteAttachmentStager(
            repository=attachment_ports.repository,
            blob_store=attachment_ports.blob_store,
        )
    _wire_platform_handler(
        mcp_registry,
        knowledge_port,
        memory_port,
        memory_extract,
        graph_port=graph_port,
        graph_write=graph_ports.write,
        web_search_port=web_search_port,
        skill_catalog=skill_catalog,
        user_skill_store=user_skill_store,
        skill_reference_max_chars=settings.skills.reference_max_chars,
        attachment_read=attachments.read_service,
        skills_self_authored_enabled=settings.skills.allow_self_authored,
        code_runner=code_runner,
        code_attachment_stager=code_attachment_stager,
    )
    mcp_registry.assert_local_handlers_wired()

    async def _clear_edit_checkpoints(*, thread_id: str) -> int:
        from palatium_ai.infrastructure.retention.checkpointer_handler import (
            clear_checkpoints_for_thread,
        )

        return await clear_checkpoints_for_thread(session_factory, thread_id=thread_id)

    session_timeline_service = SessionTimelineService(
        dialog_turn_store=dialog_turn_store,
        mcp_tool_call_repository=mcp_tool_call_repository,
        clear_checkpoints=_clear_edit_checkpoints,
    )
    # Reuse the instances the graph's memory-mutation gate already stashed pendings in;
    # a second pair would mint cards whose task ids no service can resume (060).
    memory_extract_hitl_service: MemoryExtractHitlService | None = None
    if memory_extract is not None:
        memory_extract_hitl_service = MemoryExtractHitlService(
            hitl_service=hitl_service,
            mcp_registry=mcp_registry,
            redis_client=redis_client,
            mcp_tool_call_repository=mcp_tool_call_repository,
        )
    skill_manage_service = SkillManageService(
        hitl_service=hitl_service,
        mcp_registry=mcp_registry,
        enabled=settings.skills.allow_self_authored,
        redis_client=redis_client,
        mcp_tool_call_repository=mcp_tool_call_repository,
    )
    memory_clear_service, memory_op_worker = _build_memory_op_runtime(
        settings,
        memory_port=memory_port,
        graph_write=graph_ports.write,
        hitl_service=hitl_service,
        memory_op_queue=memory_op_queue,
        redis_client=redis_client,
        session_service=session_service,
    )
    code_execute_cfg = settings.code_execute
    code_execute_service = CodeExecuteService(
        hitl_service=hitl_service,
        mcp_registry=mcp_registry,
        enabled=code_execute_cfg.enabled,
        image_digest=code_execute_cfg.image_digest,
        hitl_ttl_seconds=code_execute_cfg.hitl_ttl_seconds,
        limits=CodeExecuteLimits(
            timeout_seconds=code_execute_cfg.timeout_seconds,
            memory_mb=code_execute_cfg.memory_mb,
            cpus=code_execute_cfg.cpus,
            pids_limit=code_execute_cfg.pids_limit,
            max_stdout_bytes=code_execute_cfg.max_stdout_bytes,
            max_artifact_bytes=code_execute_cfg.max_artifact_bytes,
        ),
        redis_client=redis_client,
        mcp_tool_call_repository=mcp_tool_call_repository,
        attachment_gate=code_attachment_stager,
    )
    hitl_respond_facade = HitlRespondFacade(
        hitl_service=hitl_service,
        intent_service=intent_service,
        document_ingest_service=document_ingest_service,
        memory_save_service=memory_save_service,
        memory_forget_service=memory_forget_service,
        memory_verify_service=memory_verify_service,
        memory_clear_service=memory_clear_service,
        skill_manage_service=skill_manage_service,
        memory_consolidate_service=memory_extract_hitl_service,
        attachment_index_service=attachments.service,
        code_execute_service=code_execute_service,
        session_service=session_service,
    )

    _schedule_startup_workers(
        background_tasks,
        capability_index=capability_index,
        hitl_service=hitl_service,
        memory_extract=memory_extract,
        memory_op_worker=memory_op_worker,
    )

    return AppResources(
        settings=settings,
        mcp_registry=mcp_registry,
        intent_service=intent_service,
        session_service=session_service,
        hitl_service=hitl_service,
        kill_switch=kill_switch,
        db_engine=db_engine,
        mcp_tool_call_repository=mcp_tool_call_repository,
        redis_client=redis_client,
        dialog_turn_store=dialog_turn_store,
        memory_port=memory_port,
        memory_extract=memory_extract,
        document_ingest_service=document_ingest_service,
        memory_save_service=memory_save_service,
        memory_forget_service=memory_forget_service,
        memory_verify_service=memory_verify_service,
        memory_clear_service=memory_clear_service,
        memory_op_worker=memory_op_worker,
        skill_manage_service=skill_manage_service,
        skill_catalog=skill_catalog,
        skill_workspace=skill_workspace,
        user_skill_store=user_skill_store,
        plugin_connection_store=plugin_connection_store,
        connector_secret_store=connector_secret_store,
        connector_oauth_service=connector_oauth_service,
        mailbox_credential_service=mailbox_credential_service,
        memory_extract_hitl_service=memory_extract_hitl_service,
        code_execute_service=code_execute_service,
        checkpointer_handle=checkpointer_handle,
        background_tasks=tuple(background_tasks),
        document_export_service=document_export_service,
        session_timeline_service=session_timeline_service,
        hitl_respond_facade=hitl_respond_facade,
        graph_port=graph_port,
        graph_write_port=graph_ports.write,
        graph_ports=graph_ports,
        web_search_port=web_search_port,
        attachment_ports=attachment_ports,
        attachment_service=attachments.service,
        vision_images=attachments.vision_images,
        feedback_service=feedback_service,
        project_service=project_service,
        sed_bearer_store=SedBearerStore(redis_client),
    )


async def _ensure_neo4j_memory_schema(graph_ports: GraphPorts) -> None:
    """Idempotent MemoryFact indexes + expired_at backfill (Phase 4). Soft-fail."""
    closer = graph_ports._shared_closer
    driver = getattr(closer, "driver", None) if closer is not None else None
    if driver is None:
        return
    try:
        from palatium_ai.infrastructure.memory.neo4j_schema import ensure_memory_schema

        await ensure_memory_schema(driver)
    except Exception as exc:  # noqa: BLE001  # schema bootstrap is best-effort: API boots without indexes (082)
        # App stays up; queries work without indexes, just slower (Phase 4 DoD).
        logger.exception("neo4j.schema_bootstrap_failed", error=str(exc))


async def _hitl_sweep_loop(hitl_service: HitlService) -> None:
    """Периодически закрывает просроченные HITL-карточки."""
    while True:
        try:
            await asyncio.sleep(_HITL_SWEEP_INTERVAL_SECONDS)
            stats = await hitl_service.sweep_expired()
            if stats["escalated"] or stats["auto_rejected"] or stats.get("dead_letter"):
                logger.info(
                    "HITL sweep closed cards",
                    escalated=stats["escalated"],
                    auto_rejected=stats["auto_rejected"],
                    dead_letter=stats.get("dead_letter", 0),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001  # sweep loop must survive a failed cycle (060)
            logger.error("HITL sweep failed", error=str(exc))


async def _aclose_optional(resource: object | None) -> None:
    """Call ``aclose()`` on a resource when present; swallow close errors."""
    if resource is None:
        return
    closer = getattr(resource, "aclose", None)
    if closer is not None:
        with contextlib.suppress(Exception):
            await closer()


async def shutdown(resources: AppResources) -> None:
    """Корректно освобождает ресурсы приложения."""
    logger.info("Shutting down...")
    if resources.memory_extract is not None:
        with contextlib.suppress(Exception):
            await resources.memory_extract.stop()
    if resources.memory_op_worker is not None:
        with contextlib.suppress(Exception):
            await resources.memory_op_worker.stop()
    if resources.checkpointer_handle is not None and resources.checkpointer_handle.aclose is not None:
        with contextlib.suppress(Exception):
            await resources.checkpointer_handle.aclose()
    for task in resources.background_tasks:
        task.cancel()
    for task in resources.background_tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await resources.mcp_registry.close()
    await resources.db_engine.dispose()
    await resources.redis_client.aclose()
    await _aclose_optional(resources.memory_port)
    if resources.graph_ports is not None:
        with contextlib.suppress(Exception):
            await resources.graph_ports.aclose()
    else:
        await _aclose_optional(resources.graph_port)
        await _aclose_optional(resources.graph_write_port)
    await _aclose_optional(resources.web_search_port)
    # Last: no LLM call may outlive the loop; closes the session shared by all agents.
    await aclose_shared_client_sessions()
    logger.info("Goodbye")
