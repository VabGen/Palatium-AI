# src/palatium_ai/application/services/history_sanitation.py

"""Санация существующих тредов: план → бэкап → удаление → проверка (SPEC-003 §11 Q1).

Зачем это отдельный сервис, а не работа в скрипте: решение «удалять или нет» — доменная
политика (``domain/policies/history_sanitation.py``), а здесь живёт только механика над
хранилищем. Скрипт тогда остаётся CLI-обёрткой, и golden-тест проверяет **ту же** логику,
которую запускают в проде, а не её копию для тестов.

Порядок, который нельзя менять: сначала считается план (dry-run ничего не пишет), и только
потом ``apply`` удаляет. Бэкап пишет вызывающий (скрипт) из ``SanitationRemoval.turn`` — полный
текст реплики нужен бэкапу, но **не** отчёту: отчёт описывает удалённое числами
(``seq``/``role``/``reason``/``chars``), потому что транскрипт в логи и трассы не попадает.

Проверка после удаления. ``apply`` не доверяет тому, что ``DELETE`` сделал ровно задуманное:
он сверяет оставшиеся реплики со снимком «до» (I4/I5) и при расхождении возвращает строки из
плана (он и есть бэкап: полная строка, а не только текст) и сообщает ``rolled_back``. Молча
оставить сломанный тред нельзя — это и есть «санация прошла успешно» при испорченном диалоге.

Скан не ограничен окном: ``--all-threads`` идёт страницами по keyset-курсору и печатает
``next_cursor``, с которого продолжать. «Не нашли» при неполном скане — не «нет».
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from palatium_ai.domain.memory.turns import DialogTurn
from palatium_ai.domain.policies.history_sanitation import (
    HistorySanitationPolicy,
    RegistryFingerprintIndex,
    RegistryRatification,
    RegistryState,
    SanitationBlocked,
    SanitationEntry,
    SanitationReason,
    SanitationRegistry,
    SanitationRemoval,
    ThreadInvariantViolation,
    ThreadSanitationPlan,
    reason_totals,
    sanitation_scope_digest,
    verify_post_sanitation,
)
from palatium_ai.domain.policies.sanitation_candidates import (
    CandidateHit,
    CandidateReport,
    build_report,
    classify,
)
from palatium_ai.domain.ports.turn_state import TURN_STATE_CAS_UNDER_THREAD_LOCK

if TYPE_CHECKING:
    from palatium_ai.domain.memory.ports import HistorySanitationStore
    from palatium_ai.infrastructure.memory.sanitation_backup import SanitationBackup

#: Размер страницы скана: компромисс между числом запросов и памятью. Сами планы малы
#: (только реплики к удалению), поэтому удержание страницы не растёт с размером БД.
_PAGE_SIZE = 200


class SuspectMatch(BaseModel):
    """Совпадение, оставленное человеку: строка известна, но не удалена."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str
    blocked: SanitationBlocked


class ThreadSanitationReport(BaseModel):
    """Итог по треду: только измерения, без текста реплик."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str
    removed_count: int = Field(ge=0)
    by_reason: dict[SanitationReason, int]
    #: ``None`` — dry-run, в БД ничего не писали. Число — фактически удалённые строки.
    deleted_count: int | None = Field(default=None, ge=0)
    #: Удаление отменено проверкой I4/I5: строки возвращены, тред не изменён.
    rolled_back: bool = False
    violations: tuple[ThreadInvariantViolation, ...] = ()

    def is_complete(self) -> bool:
        """Фактически удалено ровно столько, сколько было в плане, и откатов не было."""
        if self.rolled_back or self.violations:
            return False
        return self.deleted_count is None or self.deleted_count == self.removed_count


class ApplyRefusedError(RuntimeError):
    """``--apply`` отклонён предусловием. ``reasons`` — что именно не выполнено.

    Исключение, а не флаг в отчёте: отказ должен прерывать прогон до первого ``DELETE``,
    иначе «предусловие» — это строка в логе, которую можно не прочитать.
    """

    def __init__(self, reasons: Sequence[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__("; ".join(self.reasons))


class HistorySanitationReport(BaseModel):
    """Отчёт прогона. Контракт с оператором: ``removed_count`` + ``by_reason``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    dry_run: bool
    #: Треды, в которых есть что удалять (а не все просмотренные — см. ``threads_seen``).
    threads_scanned: int = Field(ge=0)
    removed_count: int = Field(ge=0)
    by_reason: dict[SanitationReason, int]
    threads: tuple[ThreadSanitationReport, ...] = ()
    #: Сколько тредов реально просмотрено — «0 удалений» при 0 просмотренных ничего не значит.
    threads_seen: int = Field(default=0, ge=0)
    #: Скан упёрся в лимит: за его границей могли остаться грязные треды. Гейт не «зелёный».
    scan_truncated: bool = False
    #: С какого курсора продолжить полный скан (``--resume-cursor``). ``None`` — скан полон.
    next_cursor: str | None = None
    #: Совпадения, оставленные человеку (неполная пара, реплика без id).
    suspects: tuple[SuspectMatch, ...] = ()
    #: Отпечаток скоупа (реестр + треды). ``--apply`` обязан получить его от dry-run.
    registry_sha256: str | None = None
    #: Состояния записей реестра на момент прогона (счётчики, без текстов).
    registry_states: dict[RegistryState, int] | None = None

    def is_complete(self) -> bool:
        return not self.scan_truncated and not self.suspects and all(thread.is_complete() for thread in self.threads)


class SanitationScan(BaseModel):
    """Результат просмотра: план + честные измерения того, что просмотрено."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plans: tuple[ThreadSanitationPlan, ...] = ()
    threads_seen: int = Field(default=0, ge=0)
    truncated: bool = False
    next_cursor: str | None = None
    suspects: tuple[SuspectMatch, ...] = ()

    @property
    def clean(self) -> bool:
        """Гейт выкатки: просмотрено всё, и удалять нечего.

        ``truncated`` делает результат недоказанным: «не нашли» при неполном скане — это не
        «нет», поэтому гейт обязан быть красным, а не зелёным. ``suspects`` — тоже не «чисто»:
        известное совпадение, оставленное в треде, требует решения человека.
        """
        return not self.truncated and not self.plans and not self.suspects


class _ThreadWalker:
    """Keyset-обход тредов: страницы, курсор продолжения, честный ``truncated``.

    Один владелец пагинации и для плана, и для отчёта кандидатов: второй цикл разошёлся бы
    с первым на границе страницы (пропущенный тред = «чисто» при грязной базе).
    """

    def __init__(
        self,
        store: HistorySanitationStore,
        *,
        thread_ids: Sequence[str],
        limit_threads: int,
        all_threads: bool,
        cursor: str | None,
        max_threads: int | None,
    ) -> None:
        self._store = store
        self._explicit = tuple(dict.fromkeys(thread_ids))
        self._limit_threads = max(1, limit_threads)
        self._all_threads = all_threads
        self._cursor = cursor
        self._max_threads = max_threads
        self.seen = 0
        self.next_cursor: str | None = None
        self.truncated = False

    async def __aiter__(self) -> AsyncIterator[str]:
        if self._explicit:
            for thread_id in self._explicit:
                self.seen += 1
                yield thread_id
            self.next_cursor = None
            self.truncated = False
            return

        # ``remaining=None`` — режим --all-threads: идём до конца, памяти не держим.
        remaining: int | None = None if self._all_threads else self._limit_threads
        while True:
            page_limit = _PAGE_SIZE if remaining is None else min(_PAGE_SIZE, remaining)
            if self._max_threads is not None:
                page_limit = min(page_limit, self._max_threads - self.seen)
            if page_limit <= 0:
                break
            page = await self._store.list_thread_ids(limit=page_limit, cursor=self._cursor)
            for thread_id in page.thread_ids:
                self.seen += 1
                yield thread_id
            if remaining is not None:
                remaining -= len(page.thread_ids)
            self._cursor = page.next_cursor
            if self._cursor is None:
                break
            if remaining is not None and remaining <= 0:
                break
        self.next_cursor = self._cursor
        self.truncated = self._cursor is not None


class HistorySanitationService:
    """Планирует и применяет санацию. Хранилище — за портом, политика — в домене."""

    def __init__(self, *, store: HistorySanitationStore, registry: SanitationRegistry) -> None:
        self._store = store
        self._registry = registry

    async def ratify_database(self, *, max_threads: int | None = None) -> RegistryRatification:
        """Состояние каждой записи по фактическим строкам БД (полный скан, не окно).

        Скан идёт независимо от ``--thread-id``: запись, которой нет в одном треде, может
        лежать в другом, и ратификация обязана отвечать про **базу**, а не про выбранный
        оператором скоуп. Память — только хеши (``RegistryFingerprintIndex``).
        """
        index = RegistryFingerprintIndex()
        walker = _ThreadWalker(
            self._store,
            thread_ids=(),
            limit_threads=1,
            all_threads=True,
            cursor=None,
            max_threads=max_threads,
        )
        async for thread_id in walker:
            for turn in await self._store.list_turns(thread_id=thread_id):
                index.add(turn.content)
        return RegistryRatification(source="db", entries=index.verify(self._registry, source="db"))

    def ratify_turns(self, turns: Sequence[DialogTurn], *, source: Literal["fixtures"]) -> RegistryRatification:
        """Состояние записей по операторской фикстуре. Прод-ратификацией не является."""
        index = RegistryFingerprintIndex()
        for turn in turns:
            index.add(turn.content)
        return RegistryRatification(source=source, entries=index.verify(self._registry, source=source))

    def scope_digest(self, plans: Sequence[ThreadSanitationPlan]) -> str:
        """Отпечаток «реестр + набор тредов» для привязки ``--apply`` к dry-run."""
        return sanitation_scope_digest(
            entries=_used_entries(self._registry, plans),
            thread_ids=[plan.thread_id for plan in plans],
        )

    async def apply_refusals(
        self,
        plans: Sequence[ThreadSanitationPlan],
        *,
        ratification: RegistryRatification,
        expected_registry_sha256: str,
        r1_closed: bool,
    ) -> tuple[str, ...]:
        """Предусловия ``--apply``. Пустой кортеж — можно удалять.

        Проверяются пять независимых фактов, и каждый обязан быть доказан, а не предположен:
        замок покрывает и санацию, и ход (R1); записи, которые реально попадут под нож,
        ратифицированы источником этого хранилища; отпечаток скоупа совпал с dry-run; план не
        ссылается на строку, которой уже нет в реестре; ни одна удаляемая реплика не является
        опорой ``TurnState`` (иначе санация «потеряет» требование, которое на неё ссылается).
        """
        reasons: list[str] = []
        if not r1_closed:
            reasons.append(
                "R1 открыт: compare-and-swap версии TurnState не доказан под замком треда; санация может потерять TurnState",
            )
        production = getattr(self._store, "is_production", True)
        required: RegistryState = "prod_ratified" if production else "fixture_verified"
        expected_source = "db" if production else "fixtures"
        if ratification.source != expected_source:
            reasons.append(
                f"ратификация из источника {ratification.source!r}, а хранилище требует "
                f"{expected_source!r}: фикстура не доказывает прод-строку",
            )
        states = {entry.claim_sha256: entry.state for entry in ratification.entries}
        used = _used_entries(self._registry, plans)
        missing = [
            removal.decision.matched
            for plan in plans
            for removal in plan.removals
            # Хвост пары (``trigger_seq``) в реестре не лежит по построению: запись описывает
            # реплику пользователя, а ответ ассистента удаляется вместе с ней.
            if removal.decision.trigger_seq is None
            and removal.decision.matched is not None
            and self._registry.match(removal.turn.content) is None
        ]
        if missing:
            reasons.append(f"план ссылается на строки, которых нет в реестре: {len(missing)}")
        not_ratified = sorted({entry.sha256 for entry in used if states.get(entry.sha256) != required})
        if not_ratified:
            reasons.append(
                f"не все используемые записи в состоянии {required}: {len(not_ratified)} шт.",
            )
        if not expected_registry_sha256:
            reasons.append(
                "не передан отпечаток dry-run (--expected-registry-sha256): привязки к просмотренному отчёту нет",
            )
        elif self.scope_digest(plans) != expected_registry_sha256:
            reasons.append("отпечаток реестра/скоупа не совпал с dry-run отчётом")
        for plan in plans:
            context = await self._store.read_session_context(thread_id=plan.thread_id)
            anchors = _turn_state_anchors(context)
            collateral = [removal.decision.seq for removal in plan.removals if removal.turn.id in anchors]
            if collateral:
                reasons.append(
                    f"тред {plan.thread_id!r}: TurnState ссылается на удаляемые реплики "
                    f"(seq={collateral}); сначала пересоберите состояние хода",
                )
        return tuple(reasons)

    async def scan(
        self,
        *,
        thread_ids: Sequence[str] = (),
        limit_threads: int = 500,
        all_threads: bool = False,
        cursor: str | None = None,
        max_threads: int | None = None,
    ) -> SanitationScan:
        """Собрать план и **измерить**, что просмотрено. Явные ``thread_ids`` важнее перебора.

        Дубликаты id схлопываются: повторный ``--thread-id`` не должен удвоить отчёт и
        привести к попытке удалить одну реплику дважды.

        ``truncated`` — не украшение: гейт выкатки («санация прогнана, история чистая»)
        спрашивает «просмотрено всё?», и при упёршемся лимите ответ обязан быть «нет».
        """
        walker = _ThreadWalker(
            self._store,
            thread_ids=thread_ids,
            limit_threads=limit_threads,
            all_threads=all_threads,
            cursor=cursor,
            max_threads=max_threads,
        )
        plans: list[ThreadSanitationPlan] = []
        suspects: list[SuspectMatch] = []
        async for thread_id in walker:
            turns = await self._store.list_turns(thread_id=thread_id)
            if not turns:
                continue
            result = HistorySanitationPolicy.plan_thread(turns, self._registry)
            if result.plan is not None:
                plans.append(result.plan)
            suspects.extend(SuspectMatch(thread_id=thread_id, blocked=item) for item in result.blocked)
        return SanitationScan(
            plans=tuple(plans),
            threads_seen=walker.seen,
            truncated=walker.truncated,
            next_cursor=walker.next_cursor,
            suspects=tuple(suspects),
        )

    async def plan(
        self,
        *,
        thread_ids: Sequence[str] = (),
        limit_threads: int = 500,
        all_threads: bool = False,
        cursor: str | None = None,
    ) -> tuple[ThreadSanitationPlan, ...]:
        """План без измерений сканирования (совместимая обёртка над ``scan``)."""
        scan = await self.scan(
            thread_ids=thread_ids,
            limit_threads=limit_threads,
            all_threads=all_threads,
            cursor=cursor,
        )
        return scan.plans

    def summarize(
        self,
        plans: Sequence[ThreadSanitationPlan],
        *,
        scan: SanitationScan | None = None,
        ratification: RegistryRatification | None = None,
    ) -> HistorySanitationReport:
        """Dry-run отчёт: план без записи. ``deleted_count`` остаётся ``None``.

        ``registry_sha256`` печатается всегда: это единственное, что связывает ``--apply``
        с просмотренным dry-run. Состояния записей — факт источника, а не украшение отчёта.
        """
        return _report(
            plans,
            dry_run=True,
            deleted={},
            scan=scan,
            registry_sha256=self.scope_digest(plans),
            registry_states=ratification.by_state() if ratification is not None else None,
        )

    async def apply(
        self,
        plans: Sequence[ThreadSanitationPlan],
        *,
        ratification: RegistryRatification,
        expected_registry_sha256: str,
        scan: SanitationScan | None = None,
        backups: Mapping[str, SanitationBackup] | None = None,
        r1_closed: bool = TURN_STATE_CAS_UNDER_THREAD_LOCK,
    ) -> HistorySanitationReport:
        """Удалить ровно реплики плана и вернуть фактический отчёт.

        Предусловия проверяются **до** первого ``DELETE`` и не имеют «мягкого» режима:
        ратификация нужного источника, отпечаток dry-run, закрытый R1. Запись без ``id``
        останавливает прогон так же — адресно удалить её нельзя.

        После каждого треда проверяются I4/I5 и сохранность ``sessions.context`` (``TurnState``
        живёт там). Нарушение — это не строка в логе, а возврат строк: план хранит полную
        реплику, поэтому откат не зависит от того, дочитал ли оператор файл бэкапа.
        """
        refusals = await self.apply_refusals(
            plans,
            ratification=ratification,
            expected_registry_sha256=expected_registry_sha256,
            r1_closed=r1_closed,
        )
        if refusals:
            raise ApplyRefusedError(refusals)
        _require_turn_ids(plans)
        deleted: dict[str, int] = {}
        rolled_back: dict[str, bool] = {}
        violations_by_thread: dict[str, tuple[ThreadInvariantViolation, ...]] = {}
        for plan in plans:
            removed_ids = frozenset(plan.turn_ids())
            before = await self._store.list_turns(thread_id=plan.thread_id)
            deletion = await self._store.delete_turns(
                thread_id=plan.thread_id,
                turn_ids=tuple(removed_ids),
            )
            violations = verify_post_sanitation(
                before=before,
                after=deletion.remaining,
                removed_ids=removed_ids,
            )
            if not deletion.preserves_context:
                violations = (
                    *violations,
                    ThreadInvariantViolation(
                        rule="turn_state",
                        seq=0,
                        detail="удаление реплик изменило sessions.context: TurnState потерян",
                    ),
                )
            if not violations:
                deleted[plan.thread_id] = deletion.deleted_count
                continue
            backup = backups.get(plan.thread_id) if backups is not None else None
            # Откат возвращает полный снимок треда, а не только план: каскад или лишний id
            # могли удалить строку вне плана, и вернуть её можно только из снимка «до».
            if backup is not None:
                rows = backup.restore_turns()
            elif before:
                rows = before
            else:
                rows = tuple(removal.turn for removal in plan.removals)
            await self._store.insert_turns(thread_id=plan.thread_id, turns=rows)
            deleted[plan.thread_id] = 0
            rolled_back[plan.thread_id] = True
            violations_by_thread[plan.thread_id] = violations
        return _report(
            plans,
            dry_run=False,
            deleted=deleted,
            scan=scan,
            rolled_back=rolled_back,
            violations=violations_by_thread,
            registry_sha256=self.scope_digest(plans),
            registry_states=ratification.by_state(),
        )

    async def report_candidates(
        self,
        *,
        thread_ids: Sequence[str] = (),
        limit_threads: int = 500,
        all_threads: bool = False,
        cursor: str | None = None,
        max_threads: int | None = None,
    ) -> CandidateReport:
        """Найти непокрытые подозрительные реплики. Ничего не удаляет и не планирует.

        Эвристика здесь только для обнаружения: результат — отчёт для человека, а вердикт
        на удаление по-прежнему может дать только реестр (``SanitationRegistry``).
        """
        walker = _ThreadWalker(
            self._store,
            thread_ids=thread_ids,
            limit_threads=limit_threads,
            all_threads=all_threads,
            cursor=cursor,
            max_threads=max_threads,
        )
        hits: list[CandidateHit] = []
        turns_seen = 0
        async for thread_id in walker:
            turns = await self._store.list_turns(thread_id=thread_id)
            turns_seen += len(turns)
            for turn in turns:
                kind = classify(turn, self._registry)
                if kind is not None:
                    hits.append(CandidateHit.of(kind, turn))
        return build_report(
            hits,
            threads_seen=walker.seen,
            turns_seen=turns_seen,
            truncated=walker.truncated,
            next_cursor=walker.next_cursor,
        )


def _require_turn_ids(plans: Sequence[ThreadSanitationPlan]) -> None:
    for plan in plans:
        missing = [removal.decision.seq for removal in plan.removals if removal.turn.id is None]
        if missing:
            msg = f"санация: тред {plan.thread_id!r} содержит реплики без id (seq={missing}); адресное удаление невозможно"
            raise ValueError(msg)


def _turn_state_anchors(context: Mapping[str, object] | None) -> frozenset[UUID]:
    """Реплики, на которые ссылается ``TurnState.requirements[].source_turn_id``.

    Битое/чужое состояние не превращается в «ссылок нет»: неизвестный id просто не совпадёт
    ни с одной удаляемой репликой, а валидные ссылки проверяются все. Пустой набор здесь —
    честный ответ «TurnState на эти реплики не опирается», а не заглушка.
    """
    raw = (context or {}).get("turn_state")
    if not isinstance(raw, dict):
        return frozenset()
    requirements = raw.get("requirements")
    if not isinstance(requirements, list):
        return frozenset()
    anchors: set[UUID] = set()
    for item in requirements:
        if not isinstance(item, dict):
            continue
        candidate = item.get("source_turn_id")
        if not isinstance(candidate, str):
            continue
        try:
            anchors.add(UUID(candidate))
        except ValueError:
            continue
    return frozenset(anchors)


def _used_entries(registry: SanitationRegistry, plans: Sequence[ThreadSanitationPlan]) -> tuple[SanitationEntry, ...]:
    """Записи, которые реально попадут под нож в этом плане (по повторному совпадению).

    Повторное ``match`` — это и есть проверка «реестр не сменился после скана»: если строку
    убрали из файла, план перестаёт быть привязанным к записи, и отпечаток скоупа меняется.
    """
    used: dict[str, SanitationEntry] = {}
    for plan in plans:
        for removal in plan.removals:
            entry = registry.match(removal.turn.content)
            if entry is not None:
                used.setdefault(entry.sha256, entry)
    return tuple(used[key] for key in sorted(used))


def _report(
    plans: Sequence[ThreadSanitationPlan],
    *,
    dry_run: bool,
    deleted: dict[str, int],
    scan: SanitationScan | None = None,
    rolled_back: dict[str, bool] | None = None,
    violations: dict[str, tuple[ThreadInvariantViolation, ...]] | None = None,
    registry_sha256: str | None = None,
    registry_states: dict[RegistryState, int] | None = None,
) -> HistorySanitationReport:
    rollbacks = rolled_back or {}
    failed = violations or {}
    threads = tuple(
        ThreadSanitationReport(
            thread_id=plan.thread_id,
            removed_count=len(plan.removals),
            by_reason=plan.by_reason(),
            deleted_count=None if dry_run else deleted.get(plan.thread_id, 0),
            rolled_back=rollbacks.get(plan.thread_id, False),
            violations=failed.get(plan.thread_id, ()),
        )
        for plan in plans
    )
    return HistorySanitationReport(
        dry_run=dry_run,
        threads_scanned=len(plans),
        removed_count=sum(thread.removed_count for thread in threads),
        by_reason=reason_totals(removal.decision.reason for plan in plans for removal in plan.removals),
        threads=threads,
        threads_seen=scan.threads_seen if scan is not None else len(plans),
        scan_truncated=scan.truncated if scan is not None else False,
        next_cursor=scan.next_cursor if scan is not None else None,
        suspects=scan.suspects if scan is not None else (),
        registry_sha256=registry_sha256,
        registry_states=registry_states,
    )


__all__ = [
    "ApplyRefusedError",
    "HistorySanitationReport",
    "HistorySanitationService",
    "SanitationRemoval",
    "SanitationScan",
    "SuspectMatch",
    "ThreadSanitationPlan",
    "ThreadSanitationReport",
]
