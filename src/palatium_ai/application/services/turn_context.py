"""Контекст хода: один владелец порядка блоков и ролей (SPEC-003 §4/§5).

Зачем отдельный тип. До этой волны каждый агент сам решал, что попадёт в промпт и с какой
ролью: formatter клал историю строкой в JSON-пейлоад, worker — в volatile-секцию, а блоки
фактов и активного документа не собирал никто. Порядок блоков и роль реплики — это контракт
(``build_messages``), а не деталь агента, поэтому владелец один, а путей два:

* ``to_prompt_assembly()`` — контрактный путь (``build_messages``): типизированные реплики,
  ``Message``-валидация ролей (I4) и бюджет с заглушками tool-результатов (I5). Его проверяют
  контрактные и golden-тесты;
* ``to_prompt_parts()`` — живой путь (провайдерский wire через ``PromptAssemblyParts``):
  персона приходит **текстом** системного промпта пути, факты и документ хода — секциями
  context-тира, история — живыми репликами.

Почему персона текстом, а не ``Message``. Живой системный промпт документирует закрытый
протокол ``<<<…>>>`` (фенсы недоверенного текста), а конструктор реплики запрещает маркер в
**репликах диалога**. Запрет относится к тому, что сказано в диалоге; инструкция пути — не
реплика. Поэтому контрактный путь получает уже проверенную ``persona``-реплику аргументом,
а живой путь — текст, и оба идут через этот класс, а не через собственные сборки.

Состояние хода необязательно: контрактный путь без ``TurnState`` не имеет права угадывать,
с каким файлом идёт ход, поэтому ``to_prompt_assembly`` требует его явно и падает до вызова
модели, а живой путь просто не рисует блок (отсутствие файла — молчание, а не строка).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.application.services.context_builder import PromptAssembly, build_messages
from palatium_ai.domain.dialog.messages import Message
from palatium_ai.domain.llm.models import DocumentPart, ImagePart
from palatium_ai.domain.memory.known_facts import render_fact_blocks
from palatium_ai.domain.memory.profile_facts import ProfileFact
from palatium_ai.domain.memory.recent_notes import render_recent_notes
from palatium_ai.domain.policies.prompt_assembly import PromptAssemblyParts
from palatium_ai.domain.turn.address_block import render_address_formality
from palatium_ai.domain.turn.document_block import render_active_document
from palatium_ai.domain.turn.state import TurnState

#: Локаль блока фактов, когда ``TurnState`` ещё не загружен: тот же дефолт, что у
#: ``TurnState.locale``. Это не догадка о языке ответа — язык ответа задаёт форматер.
_FALLBACK_LOCALE = "ru-RU"


def _block_text(blocks: tuple[Message, ...], *, origin: str) -> str:
    """Текст одного банка фактов; отсутствие банка — пустая строка (блок не рисуется)."""
    for block in blocks:
        if block.origin == origin:
            return block.content
    return ""


class TurnContext(BaseModel):
    """Данные одного хода, из которых собирается промпт. Чистые данные: ноль I/O."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Текст системного промпта пути (идентичность + правила). Не ``Message``: см. модуль.
    persona_text: str = Field(min_length=1, max_length=200_000)
    #: Слова пользователя этого хода (последняя реплика). Может быть пустой на путях, где
    #: вопрос лежит в пейлоаде (formatter): пустая строка — «вопроса здесь нет», не догадка.
    user_text: str = ""
    token_budget: int = Field(default=60_000, ge=1)
    #: Профиль пользователя, прочитанный ``memory_recall.load_profile`` (SPEC-005, I8).
    facts: tuple[ProfileFact, ...] = ()
    #: Заметки пользователя этого треда (scratchpad-пины, D4b-2): прямая просьба, а не
    #: факт о человеке. Пустой кортеж — заметок нет, блок не рисуется.
    recent_notes: tuple[str, ...] = ()
    #: История хода живыми репликами (``domain/dialog/history.history_messages``).
    history: tuple[Message, ...] = ()
    #: Результаты инструментов — отдельный источник, не история (I4).
    tool_results: tuple[Message, ...] = ()
    #: Состояние хода: с каким документом работаем (SPEC-002). ``None`` — неизвестно.
    state: TurnState | None = None

    @model_validator(mode="after")
    def _no_tool_results_in_history(self) -> TurnContext:
        """Два источника tool-результатов = удвоенные тела файлов в промпте."""
        if any(message.origin == "tool_result" for message in self.history):
            msg = "tool results come via tool_results, not history"
            raise ValueError(msg)
        return self

    @property
    def fact_blocks(self) -> tuple[Message, ...]:
        """Банки фактов (``memory_facts``/``memory_inferred``), в порядке контракта.

        Два банка — две реплики: подтверждённое и выведенное нельзя склеить в один текст,
        иначе заголовок «KNOWN FACTS» снова окажется над догадкой (D4b).
        """
        return render_fact_blocks(self.facts, locale=self._locale)

    @property
    def active_document_block(self) -> Message | None:
        """``ACTIVE DOCUMENT`` как реплика (``system``/``turn_state``) или ``None``."""
        if self.state is None:
            return None
        return render_active_document(self.state)

    @property
    def address_formality_block(self) -> Message | None:
        """``ADDRESS FORMALITY`` как реплика (``system``/``turn_state``) или ``None``."""
        if self.state is None:
            return None
        return render_address_formality(self.state)

    @property
    def _locale(self) -> str:
        return self.state.locale if self.state is not None else _FALLBACK_LOCALE

    def to_prompt_assembly(self, *, persona: Message) -> PromptAssembly:
        """Контрактный путь: ``build_messages`` с проверкой ролей и бюджета.

        ``persona`` передаётся вызывающим: он же решает, какая строка идентичности у пути,
        и проходит валидатор реплики (``role=system``/``origin=persona``, без ``<<<``).
        """
        if self.state is None:
            msg = (
                "to_prompt_assembly needs TurnState: without it the contract path cannot say "
                "which document the turn works on, and guessing is forbidden (SPEC-002)"
            )
            raise ValueError(msg)
        return build_messages(
            persona=persona,
            state=self.state,
            user_text=self.user_text,
            token_budget=self.token_budget,
            facts=self.facts,
            recent_notes=self.recent_notes,
            history=self.history,
            tool_results=self.tool_results,
        )

    def to_prompt_parts(
        self,
        *,
        user_content: str,
        system_identity: str = "",
        project_agents_md: str = "",
        tool_guidance: str = "",
        memory_block: str = "",
        timestamp: str = "",
        image_parts: tuple[ImagePart, ...] = (),
        document_parts: tuple[DocumentPart, ...] = (),
    ) -> PromptAssemblyParts:
        """Живой путь: те же блоки и роли в провайдерской раскладке тиров.

        ``system_identity`` по умолчанию — ``persona_text`` этого контекста: у пути одна
        идентичность, и второй её копии в вызове быть не должно.

        Факты раскладываются по двум полям (``known_facts_block``/``profile_inferred_block``):
        у банка догадок свой заголовок, поэтому статус не зависит от того, что вызывающий
        сделает с текстом. Заметки треда — третье поле (``recent_notes_block``, D4b-2).
        """
        fact_blocks = self.fact_blocks
        document_block = self.active_document_block
        address_block = self.address_formality_block
        notes_block = render_recent_notes(self.recent_notes)
        return PromptAssemblyParts(
            system_identity=system_identity or self.persona_text,
            project_agents_md=project_agents_md,
            tool_guidance=tool_guidance,
            known_facts_block=_block_text(fact_blocks, origin="memory_facts"),
            profile_inferred_block=_block_text(fact_blocks, origin="memory_inferred"),
            turn_state_block="" if document_block is None else document_block.content,
            address_formality_block="" if address_block is None else address_block.content,
            recent_notes_block="" if notes_block is None else notes_block.content,
            memory_block=memory_block,
            dialog_messages=self.history,
            timestamp=timestamp,
            user_content=user_content,
            image_parts=image_parts,
            document_parts=document_parts,
        )


__all__ = ["TurnContext"]
