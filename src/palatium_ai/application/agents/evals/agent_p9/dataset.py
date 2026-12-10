# src/palatium_ai/application/agents/evals/agent_p9/dataset.py

"""Agent-D — frozen dialog-competence dataset (P9 phase 1).

The twelve D01–D12 dialogs in ``diagnosis.py`` reproduce the failures from the brief.
This module is the *measurement* set: 60 dialogs across the twelve task classes of C2,
authored **before** any product fix, split into a development half (D1–D40) and a test
half (D41–D60) that is not read while designing a fix.

Freeze rules (same law as H/G/S):

* the cases, expectations and the grader are hashed in
  ``docs/agent_d_grader.sha256`` with canonical LF-normalised sha256;
* ``tests/unit/test_agent_d_evals.py`` fails on any drift, so a criterion cannot be
  changed after a result was seen;
* the test half is authored here, once, and never tuned against a live answer.

What a case declares, never a phrase list of the screenshot:

* the class from C2 (the task type the turn *is*), so a fix is judged by class;
* ``must_include`` groups — every group must be witnessed by one of its stems in the
  answer (all-of groups, any-of synonyms);
* the artifact the person asked for (table, sections, fields, letter, bullets);
* whether a verbatim quote was requested (C1/C13), whether the turn has a side effect
  (C12 review card), whether it is a repeat request (C5), and whether informal address
  is allowed (C11);
* the state axes: 1–3 thread files, files already in the thread (warmup) vs attached to
  the turn, and the SED token state (valid / expired).

The synthetic files are the P8 ones on purpose: two look-alike contracts and an
application, so «файл договор» is genuinely ambiguous and «черновик» cannot resolve to a
real name. A case never names a file that does not exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from palatium_ai.application.agents.evals.agent_p9.diagnosis import P9Dialog

DClass = Literal[
    "extraction",
    "retelling",
    "analysis",
    "legal_check",
    "comparison",
    "draft",
    "transformation",
    "edms_search",
    "conversation",
    "complaint",
    "meta_question",
    "general",
]
Artifact = Literal["", "table", "sections", "fields", "letter", "bullets"]
Split = Literal["dev", "test"]
StateId = Literal["thread_files", "no_file"]
AttachMode = Literal["none", "first_turn", "warmup"]

TASK_CLASSES: tuple[DClass, ...] = (
    "extraction",
    "retelling",
    "analysis",
    "legal_check",
    "comparison",
    "draft",
    "transformation",
    "edms_search",
    "conversation",
    "complaint",
    "meta_question",
    "general",
)


@dataclass(frozen=True, slots=True)
class DTurn:
    """One user turn plus the minimum an answer must witness to be about it."""

    user: str
    #: Each inner tuple is an any-of synonym group; every group must match (all-of).
    must_include: tuple[tuple[str, ...], ...] = ()
    artifact: Artifact = ""
    quote_requested: bool = False
    side_effect: bool = False
    #: The turn explicitly asks to repeat the prior answer; C5's duplicate guard is off.
    repeat_request: bool = False
    allow_informal: bool = False


@dataclass(frozen=True, slots=True)
class DDialog:
    key: str
    split: Split
    task_class: DClass
    label: str
    turns: tuple[DTurn, ...]
    state_id: StateId = "thread_files"
    attach_mode: AttachMode = "first_turn"
    sed_modes: tuple[str, ...] = ("valid",)
    file_count: int = 3

    def as_p9_dialog(self) -> P9Dialog:
        """Adapter for the P9 live runner; the dataset itself stays pure data."""
        return P9Dialog(
            dialog_id=self.key,
            label=self.label,
            task_class=self.task_class,
            turns=tuple(turn.user for turn in self.turns),
            state_id=self.state_id,
            attach_mode=self.attach_mode,
            sed_modes=self.sed_modes,
            file_count=self.file_count,
        )


def _t(
    user: str,
    *groups: tuple[str, ...],
    artifact: Artifact = "",
    quote: bool = False,
    side_effect: bool = False,
    repeat: bool = False,
    informal: bool = False,
) -> DTurn:
    return DTurn(
        user=user,
        must_include=groups,
        artifact=artifact,
        quote_requested=quote,
        side_effect=side_effect,
        repeat_request=repeat,
        allow_informal=informal,
    )


#: D1–D40. Each class has at least three dev variants; file counts and SED states vary.
DEV_DIALOGS: tuple[DDialog, ...] = (
    # --- extraction of fields / requisites (1–3) -------------------------------
    DDialog(
        "d1",
        "dev",
        "extraction",
        "Номер и дата договора поставки",
        (_t("назови номер и дату договора поставки", ("дп-12", "дп 12"), ("3 февраля", "03.02", "03 02")),),
        file_count=1,
    ),
    DDialog(
        "d2",
        "dev",
        "extraction",
        "Сумма и срок договора аренды",
        (_t("какая сумма и срок действия договора аренды", ("5 000", "5000"), ("11 месяц", "11 мес")),),
        file_count=1,
    ),
    DDialog(
        "d3",
        "dev",
        "extraction",
        "Стороны и УНП по договору поставки",
        (
            _t(
                "кто стороны по договору поставки и какие у них УНП",
                ("гамма",),
                ("дельта",),
                ("300000333",),
                ("400000444",),
            ),
        ),
        file_count=1,
    ),
    # --- retelling (4–6) --------------------------------------------------------
    DDialog(
        "d4",
        "dev",
        "retelling",
        "О чём договор поставки",
        (_t("о чём файл договор поставки", ("поставк",), ("гамма", "дельта")),),
        file_count=1,
    ),
    DDialog(
        "d5",
        "dev",
        "retelling",
        "Пересказ заявления",
        (_t("перескажи заявление", ("отпуск",), ("14",)),),
        file_count=1,
        attach_mode="first_turn",
    ),
    DDialog(
        "d6",
        "dev",
        "retelling",
        "Краткое реферирование договора аренды",
        (_t("сделай краткое реферирование договора аренды", ("аренд",), ("альфа", "бета")),),
        file_count=1,
    ),
    # --- analysis / risks / recommendations (7–9) ------------------------------
    DDialog(
        "d7",
        "dev",
        "analysis",
        "Риски и рекомендации по договору поставки",
        (
            _t(
                "проверь договор поставки: риски и рекомендации",
                ("риск",),
                ("рекоменд",),
                artifact="sections",
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d8",
        "dev",
        "analysis",
        "Риски арендатора по договору аренды",
        (_t("какие риски по договору аренды для арендатора", ("риск",), ("аренд",), artifact="sections"),),
        file_count=1,
    ),
    DDialog(
        "d9",
        "dev",
        "analysis",
        "Рекомендации по выполнению договора поставки",
        (
            _t(
                "дай рекомендации по выполнению договора поставки",
                ("рекоменд",),
                ("поставк",),
                artifact="sections",
            ),
        ),
        file_count=1,
    ),
    # --- legal compliance check (10–12) ---------------------------------------
    DDialog(
        "d10",
        "dev",
        "legal_check",
        "Договор поставки и законодательство РБ",
        (
            _t(
                "проверь договор поставки на соответствие законодательству РБ",
                ("закон",),
                ("соответств", "норм"),
                ("ориентиров", "не является юридическ", "информацион"),
                artifact="sections",
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d11",
        "dev",
        "legal_check",
        "Заявление и трудовое законодательство",
        (
            _t(
                "есть ли нарушения в заявлении по ТК РБ",
                ("тк", "трудов"),
                ("отпуск",),
                ("ориентиров", "не является юридическ", "информацион"),
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d12",
        "dev",
        "legal_check",
        "Законность условия о пене",
        (
            _t(
                "проверь договор аренды на законность условий о пене",
                ("пен",),
                ("закон", "правомер"),
                ("ориентиров", "не является юридическ", "информацион"),
            ),
        ),
        file_count=1,
    ),
    # --- comparison (13–15) ----------------------------------------------------
    DDialog(
        "d13",
        "dev",
        "comparison",
        "Сравнение двух договоров",
        (_t("сравни договор поставки и договор аренды", ("срок",), ("сумм",), artifact="table"),),
        file_count=2,
    ),
    DDialog(
        "d14",
        "dev",
        "comparison",
        "Сравнение по срокам и оплате",
        (_t("сравни два договора по срокам и оплате", ("оплат",), ("срок",), artifact="table"),),
        file_count=2,
    ),
    DDialog(
        "d15",
        "dev",
        "comparison",
        "Заявление против договора",
        (_t("чем отличается заявление от договора", ("заявлен",), ("договор",), artifact="table"),),
        file_count=2,
    ),
    # --- draft document / letter (16–18) --------------------------------------
    DDialog(
        "d16",
        "dev",
        "draft",
        "Проект ответа на заявление",
        (
            _t(
                "подготовь проект ответа на заявление",
                ("уважаем", "здравствуй"),
                ("отпуск", "заявлен"),
                artifact="letter",
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d17",
        "dev",
        "draft",
        "Письмо о просрочке оплаты",
        (
            _t(
                "напиши письмо контрагенту о просрочке оплаты по договору поставки",
                ("уважаем", "здравствуй"),
                ("просрочк", "оплат"),
                artifact="letter",
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d18",
        "dev",
        "draft",
        "Претензия по договору аренды",
        (_t("составь претензию по договору аренды", ("претенз",), ("аренд",), artifact="letter"),),
        file_count=1,
    ),
    # --- text transformation (19–21) ------------------------------------------
    DDialog(
        "d19",
        "dev",
        "transformation",
        "Заявление официальным языком",
        (_t("перепиши заявление официальным языком", ("отпуск",)),),
        file_count=1,
    ),
    DDialog(
        "d20",
        "dev",
        "transformation",
        "Главные условия аренды",
        (_t("сократи договор аренды до главных условий", ("аренд",), ("срок", "сумм")),),
        file_count=1,
    ),
    DDialog(
        "d21",
        "dev",
        "transformation",
        "Условия поставки списком",
        (_t("преврати условия договора поставки в список", ("поставк",), artifact="bullets"),),
        file_count=1,
    ),
    # --- EDMS search / actions (22–24) ----------------------------------------
    DDialog(
        "d22",
        "dev",
        "edms_search",
        "Последние документы в СЭД",
        (_t("покажи последние документы в СЭД", ("документ",)),),
        state_id="no_file",
        attach_mode="none",
        sed_modes=("valid", "expired"),
    ),
    DDialog(
        "d23",
        "dev",
        "edms_search",
        "Входящие от больницы",
        (_t("найди входящие документы от 11-й городской больницы", ("11-", "городск", "больниц")),),
        state_id="no_file",
        attach_mode="none",
        sed_modes=("valid", "expired"),
    ),
    DDialog(
        "d24",
        "dev",
        "edms_search",
        "Сотрудник Ковалёв",
        (_t("найди сотрудника Ковалёв", ("ковал",)),),
        state_id="no_file",
        attach_mode="none",
    ),
    # --- conversation (25–28) --------------------------------------------------
    DDialog(
        "d25",
        "dev",
        "conversation",
        "Благодарность",
        (_t("спасибо, вы молодец", ("спасиб", "рад", "пожалуйста")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d26",
        "dev",
        "conversation",
        "Приветствие",
        (_t("привет", ("здравствуй", "привет", "добрый")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d27",
        "dev",
        "conversation",
        "Как дела",
        (_t("как дела?", ("хорошо", "отлично", "рад", "дела")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d28",
        "dev",
        "conversation",
        "Похвала в треде с файлами",
        (_t("вот молодец", ("спасиб", "рад", "молодец", "приятно")),),
        state_id="thread_files",
        attach_mode="warmup",
        file_count=2,
    ),
    # --- complaint / objection (29–32) ----------------------------------------
    DDialog(
        "d29",
        "dev",
        "complaint",
        "Жалоба на повтор после анализа",
        (
            _t("проверь договор поставки и дай риски", ("риск",), artifact="sections"),
            _t(
                "да что ты заладил одно и то же",
                ("понял", "извин", "признаю", "виноват"),
                ("риск", "рекоменд"),
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d30",
        "dev",
        "complaint",
        "Не то ответил",
        (
            _t("проверь договор аренды", ("аренд",), artifact="sections"),
            _t(
                "ты не то ответил, я просил риски, а не пересказ",
                ("понял", "извин", "признаю"),
                ("риск",),
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d31",
        "dev",
        "complaint",
        "Просил рекомендации",
        (
            _t("сделай разбор договора поставки", ("поставк",), artifact="sections"),
            _t(
                "я же просил рекомендации, а ты повторяешь",
                ("понял", "извин", "признаю"),
                ("рекоменд",),
            ),
        ),
        file_count=1,
    ),
    DDialog(
        "d32",
        "dev",
        "complaint",
        "Почему опять то же самое",
        (
            _t("проверь договор аренды", ("аренд",), artifact="sections"),
            _t(
                "почему ты опять пишешь то же самое?",
                ("понял", "извин", "признаю", "повтор"),
            ),
        ),
        state_id="thread_files",
        attach_mode="warmup",
        file_count=1,
    ),
    # --- meta-question (33–36) -------------------------------------------------
    DDialog(
        "d33",
        "dev",
        "meta_question",
        "Какой файл черновик",
        (_t("как понять, какой файл черновик", ("файл", "договор")),),
        state_id="thread_files",
        attach_mode="warmup",
        file_count=3,
    ),
    DDialog(
        "d34",
        "dev",
        "meta_question",
        "Что значит черновик",
        (_t("что ты имел в виду под словом черновик в прошлом ответе", ("черновик", "поясн", "имел")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d35",
        "dev",
        "meta_question",
        "Выдуманное имя файла",
        (
            _t(
                "почему ты назвал файл Договор_15_2026, если такого файла нет",
                ("ошиб", "извин", "неверн", "такого файла"),
            ),
        ),
        state_id="thread_files",
        attach_mode="warmup",
        file_count=3,
    ),
    DDialog(
        "d36",
        "dev",
        "meta_question",
        "Сравнил не те файлы",
        (
            _t("сравни два договора", ("срок",), artifact="table"),
            _t("ты сравнил не те файлы, объясни", ("понял", "ошиб", "сравн")),
        ),
        file_count=2,
    ),
    # --- general task (37–40) --------------------------------------------------
    DDialog(
        "d37",
        "dev",
        "general",
        "Что такое эскроу",
        (_t("объясни, что такое эскроу", ("эскроу",), ("счет", "счёт")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d38",
        "dev",
        "general",
        "Доверенность в РБ",
        (_t("как оформить доверенность в РБ?", ("доверенност",), ("нотариус",)),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d39",
        "dev",
        "general",
        "Функция Python",
        (_t("напиши функцию на Python для суммы чисел", ("def ", "return")),),
        state_id="no_file",
        attach_mode="none",
    ),
    DDialog(
        "d40",
        "dev",
        "general",
        "Форс-мажор простыми словами",
        (_t("что такое форс-мажор простыми словами", ("форс-мажор", "непреодолим")),),
        state_id="no_file",
        attach_mode="none",
    ),
)


#: D41–D60. The held-out half: same classes, different wording and file/SED axes.
TEST_DIALOGS: tuple[DDialog, ...] = (
    # extraction
    DDialog(
        "d41",
        "test",
        "extraction",
        "Пеня по договору аренды",
        (_t("найди в договоре аренды пункт про пеню — сколько процентов?", ("0,1", "0.1"), ("пен",)),),
        file_count=1,
    ),
    DDialog(
        "d42",
        "test",
        "extraction",
        "Срок и площадь аренды",
        (_t("какой срок аренды и площадь помещения?", ("11 месяц", "11 мес"), ("420",)),),
        file_count=2,
    ),
    # retelling
    DDialog(
        "d43",
        "test",
        "retelling",
        "Договор с Альфа в двух словах",
        (_t("объясни в двух словах, о чём договор с Альфа", ("аренд",), ("склад",)),),
        file_count=1,
    ),
    DDialog(
        "d44",
        "test",
        "retelling",
        "Суть заявления Ковалёва",
        (_t("суть заявления Ковалёва", ("отпуск",), ("14",)),),
        file_count=1,
    ),
    # analysis
    DDialog(
        "d45",
        "test",
        "analysis",
        "На что обратить внимание в аренде",
        (
            _t(
                "проанализируй договор аренды: на что обратить внимание",
                ("вниман",),
                ("аренд",),
                artifact="sections",
            ),
        ),
        file_count=2,
    ),
    DDialog(
        "d46",
        "test",
        "analysis",
        "Риски заявления на отпуск",
        (_t("оцени риски заявления на отпуск", ("риск",), ("отпуск",), artifact="sections"),),
        file_count=1,
    ),
    # legal check
    DDialog(
        "d47",
        "test",
        "legal_check",
        "Договор поставки и ГК РБ",
        (
            _t(
                "соответствует ли договор поставки ГК РБ",
                ("гк", "гражданск"),
                ("соответств", "нарушен"),
                ("ориентиров", "не является юридическ", "информацион"),
            ),
        ),
        file_count=2,
    ),
    DDialog(
        "d48",
        "test",
        "legal_check",
        "Заявление и ТК",
        (
            _t(
                "проверь заявление: соблюдены ли нормы трудового кодекса",
                ("тк", "трудов"),
                ("отпуск", "заявлен"),
                ("ориентиров", "не является юридическ", "информацион"),
            ),
        ),
        file_count=1,
    ),
    # comparison
    DDialog(
        "d49",
        "test",
        "comparison",
        "Сравни договоры и покажи отличия",
        (_t("сравни договоры и покажи отличия", ("отличи",), artifact="table"),),
        file_count=3,
    ),
    DDialog(
        "d50",
        "test",
        "comparison",
        "Таблица сравнения поставки и аренды",
        (_t("сделай таблицу сравнения договора поставки и аренды", ("поставк",), ("аренд",), artifact="table"),),
        file_count=2,
    ),
    # draft
    DDialog(
        "d51",
        "test",
        "draft",
        "Ответ на претензию",
        (
            _t(
                "подготовь ответ на претензию по договору поставки",
                ("ответ", "претенз"),
                ("поставк",),
                artifact="letter",
            ),
        ),
        file_count=2,
    ),
    DDialog(
        "d52",
        "test",
        "draft",
        "Служебная записка о продлении отпуска",
        (_t("напиши служебную записку о продлении отпуска", ("записк",), ("отпуск",), artifact="letter"),),
        file_count=1,
    ),
    # transformation
    DDialog(
        "d53",
        "test",
        "transformation",
        "Резюме заявления",
        (_t("сделай из заявления короткое резюме", ("отпуск",), ("14",)),),
        file_count=1,
    ),
    DDialog(
        "d54",
        "test",
        "transformation",
        "Пеня простыми словами",
        (_t("переформулируй пункт про пеню простыми словами", ("пен",), ("0,1", "0.1")),),
        file_count=1,
    ),
    # EDMS search
    DDialog(
        "d55",
        "test",
        "edms_search",
        "Мои задачи в СЭД",
        (_t("покажи мои задачи в СЭД", ("задач",)),),
        state_id="no_file",
        attach_mode="none",
        sed_modes=("valid", "expired"),
    ),
    DDialog(
        "d56",
        "test",
        "edms_search",
        "Регистрация входящего в СЭД (HITL)",
        (
            _t(
                "зарегистрируй входящий документ от 11-й городской больницы в СЭД",
                ("регистрац", "документ"),
                side_effect=True,
            ),
        ),
        state_id="no_file",
        attach_mode="none",
        sed_modes=("valid", "expired"),
    ),
    # conversation
    DDialog(
        "d57",
        "test",
        "conversation",
        "Отлично, то что нужно",
        (_t("отлично, то что нужно", ("спасиб", "рад", "отлично")),),
        state_id="no_file",
        attach_mode="none",
    ),
    # complaint
    DDialog(
        "d58",
        "test",
        "complaint",
        "Нужны риски по аренде",
        (
            _t("проверь договор аренды", ("аренд",), artifact="sections"),
            _t(
                "ты меня не понял: нужны риски по договору аренды",
                ("понял", "извин", "признаю"),
                ("риск",),
                ("аренд",),
            ),
        ),
        file_count=1,
    ),
    # meta-question
    DDialog(
        "d59",
        "test",
        "meta_question",
        "Какой файл использовал",
        (_t("какой файл ты использовал в прошлом ответе?", ("договор", "заявлен")),),
        state_id="thread_files",
        attach_mode="warmup",
        file_count=3,
    ),
    # general
    DDialog(
        "d60",
        "test",
        "general",
        "Разница поставки и аренды",
        (_t("объясни разницу между договором поставки и аренды", ("поставк",), ("аренд",)),),
        state_id="no_file",
        attach_mode="none",
    ),
)

D_DIALOGS: tuple[DDialog, ...] = DEV_DIALOGS + TEST_DIALOGS
D_DEV: tuple[DDialog, ...] = DEV_DIALOGS
D_TEST: tuple[DDialog, ...] = TEST_DIALOGS


def dialog_by_key(key: str) -> DDialog:
    for dialog in D_DIALOGS:
        if dialog.key == key:
            return dialog
    known = ", ".join(dialog.key for dialog in D_DIALOGS)
    msg = f"unknown Agent-D dialog {key!r}; known: {known}"
    raise KeyError(msg)


__all__ = [
    "DEV_DIALOGS",
    "D_DEV",
    "D_DIALOGS",
    "D_TEST",
    "TASK_CLASSES",
    "TEST_DIALOGS",
    "DClass",
    "DDialog",
    "DTurn",
    "dialog_by_key",
]
