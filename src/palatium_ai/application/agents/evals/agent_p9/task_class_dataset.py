# src/palatium_ai/application/agents/evals/agent_p9/task_class_dataset.py

"""P9 C2 — the frozen labelled set for the ``task_class`` axis.

The class decides *how* an answer may be grounded (C3) and whether a deterministic render
may replace the model's answer (C1), so it is measured before it is allowed to move a
route. The set is deliberately broad: Russian conversational turns, typos, transliteration,
bilingual asks, and dialog continuations — not the phrases from the diagnosis screenshots.

Split: ``dev`` (tuning, 120) + ``test`` (acceptance, 40). The catalog is frozen by the
canonical-LF sha256 in ``docs/agent_p9_task_class.sha256``; changing a label means updating
that file in the same change, so a silent dataset edit cannot buy accuracy.

Inclusion threshold (owner 2026-12-10): accuracy >= 0.90 on ``test`` BEFORE routing reads
the axis. Below confidence 0.7 a sample still counts as a miss — the product ignores the
class there, so a lucky low-confidence label is not a win.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.types.axes import ContinuationKind, TaskClass

TaskClassSplit = Literal["dev", "test"]

#: Owner's gate: the classifier is not wired into routing below this test accuracy.
TASK_CLASS_ACCEPTANCE_ACCURACY: float = 0.90


@dataclass(frozen=True, slots=True)
class TaskClassSample:
    """One labelled user turn with the structural context the classifier really sees."""

    sample_id: str
    text: str
    gold: TaskClass
    split: TaskClassSplit
    has_prior_dialog: bool = False
    has_thread_files: bool = False
    attachment_count: int = 0
    continuation_kind: ContinuationKind | None = None


def _s(
    sample_id: str,
    text: str,
    gold: TaskClass,
    *,
    split: TaskClassSplit,
    prior: bool = False,
    files: bool = False,
    attachments: int = 0,
    continuation: ContinuationKind | None = None,
) -> TaskClassSample:
    return TaskClassSample(
        sample_id=sample_id,
        text=text,
        gold=gold,
        split=split,
        has_prior_dialog=prior,
        has_thread_files=files,
        attachment_count=attachments,
        continuation_kind=continuation,
    )


# --- dev: 120 (10 per class) -------------------------------------------------

TASK_CLASS_DEV: tuple[TaskClassSample, ...] = (
    # extraction
    _s("x-d01", "скажи номер договора и дату подписания", "extraction", split="dev", prior=True, files=True),
    _s("x-d02", "какая сумма контракта?", "extraction", split="dev", attachments=1),
    _s("x-d03", "выпиши ИНН и УНП поставщика", "extraction", split="dev", attachments=1),
    _s("x-d04", "кто подписал со стороны покупателя?", "extraction", split="dev", attachments=1),
    _s("x-d05", "какой срок оплаты прописан?", "extraction", split="dev", attachments=1),
    _s("x-d06", "skazhi nomer dogovora pozhaluysta", "extraction", split="dev", prior=True, files=True),
    _s("x-d07", "а какая дата у приказа?", "extraction", split="dev", prior=True, files=True),
    _s("x-d08", "дай реквизиты сторон списком", "extraction", split="dev", attachments=1),
    _s("x-d09", "в какой валюте указана цена?", "extraction", split="dev", attachments=1),
    _s("x-d10", "what is the contract number and effective date?", "extraction", split="dev", attachments=1),
    # retelling
    _s("r-d01", "о чём этот документ?", "retelling", split="dev", attachments=1),
    _s("r-d02", "сделай реферирование файла", "retelling", split="dev", attachments=1),
    _s("r-d03", "перескажи кратко, о чём договор", "retelling", split="dev", attachments=1),
    _s("r-d04", "суммируй содержание письма", "retelling", split="dev", attachments=1),
    _s("r-d05", "что написано в этом приказе?", "retelling", split="dev", attachments=1),
    _s("r-d06", "дай краткое содержание документа", "retelling", split="dev", prior=True, files=True),
    _s("r-d07", "в двух словах, что тут?", "retelling", split="dev", prior=True, files=True),
    _s("r-d08", "summarize the attached letter", "retelling", split="dev", attachments=1),
    _s("r-d09", "сделай выжимку по файлу", "retelling", split="dev", attachments=1),
    _s("r-d10", "перескажи текст документа своими словами", "retelling", split="dev", attachments=1),
    # analysis
    _s("a-d01", "проверь файл и скажи, какие риски", "analysis", split="dev", attachments=1),
    _s("a-d02", "что не так с этим договором?", "analysis", split="dev", attachments=1),
    _s("a-d03", "дай рекомендации по этому соглашению", "analysis", split="dev", attachments=1),
    _s("a-d04", "проанализируй документ и найди слабые места", "analysis", split="dev", attachments=1),
    _s("a-d05", "на что обратить внимание в договоре?", "analysis", split="dev", attachments=1),
    _s("a-d06", "разбери письмо: есть ли подводные камни", "analysis", split="dev", attachments=1),
    _s("a-d07", "сделай полный разбор файла", "analysis", split="dev", prior=True, files=True),
    _s("a-d08", "review the contract and flag the gaps", "analysis", split="dev", attachments=1),
    _s("a-d09", "оцени, насколько выгодные условия", "analysis", split="dev", attachments=1),
    _s("a-d10", "какие ошибки в этом приказе?", "analysis", split="dev", attachments=1),
    # legal_check
    _s("l-d01", "проверь на соответствие законодательству РБ", "legal_check", split="dev", attachments=1),
    _s("l-d02", "есть ли нарушения трудового кодекса?", "legal_check", split="dev", attachments=1),
    _s("l-d03", "соответствует ли договор требованиям закона?", "legal_check", split="dev", attachments=1),
    _s("l-d04", "нарушает ли это положение ГК?", "legal_check", split="dev", attachments=1),
    _s("l-d05", "проверь документ на законность", "legal_check", split="dev", attachments=1),
    _s("l-d06", "есть ли здесь противоречия с нормативкой?", "legal_check", split="dev", attachments=1),
    _s("l-d07", "is this contract compliant with GDPR?", "legal_check", split="dev", attachments=1),
    _s("l-d08", "проверь приказ на соответствие инструкции по делопроизводству", "legal_check", split="dev", attachments=1),
    _s("l-d09", "не противоречит ли это постановлению правительства?", "legal_check", split="dev", attachments=1),
    _s("l-d10", "юридическая проверка: всё ли по закону?", "legal_check", split="dev", prior=True, files=True),
    # comparison
    _s("c-d01", "сравни два договора между собой", "comparison", split="dev", attachments=2),
    _s("c-d02", "покажи отличия между файлами", "comparison", split="dev", prior=True, files=True),
    _s("c-d03", "чем отличается первая версия от второй?", "comparison", split="dev", prior=True, files=True),
    _s("c-d04", "сопоставь оба документа по условиям", "comparison", split="dev", attachments=2),
    _s("c-d05", "сравни этот договор с предыдущим", "comparison", split="dev", prior=True, files=True, attachments=1),
    _s("c-d06", "compare both attachments and list differences", "comparison", split="dev", attachments=2),
    _s("c-d07", "что изменилось по сравнению с прошлой редакцией?", "comparison", split="dev", prior=True, files=True),
    _s("c-d08", "сравни условия оплаты в двух файлах", "comparison", split="dev", attachments=2),
    _s("c-d09", "в чём разница между этими двумя актами?", "comparison", split="dev", attachments=2),
    _s("c-d10", "сделай сравнительную таблицу по двум документам", "comparison", split="dev", attachments=2),
    # draft
    _s("w-d01", "подготовь проект ответа на обращение", "draft", split="dev", prior=True),
    _s("w-d02", "напиши письмо контрагенту о переносе сроков", "draft", split="dev"),
    _s("w-d03", "составь ответ на претензию", "draft", split="dev", attachments=1),
    _s("w-d04", "сделай проект приказа о приёме на работу", "draft", split="dev"),
    _s("w-d05", "напиши официальный отказ", "draft", split="dev"),
    _s("w-d06", "draft a reply to the customer complaint", "draft", split="dev", attachments=1),
    _s("w-d07", "подготовь сопроводительное письмо", "draft", split="dev"),
    _s("w-d08", "составь уведомление о расторжении договора", "draft", split="dev", prior=True),
    _s("w-d09", "напиши служебную записку о закупке", "draft", split="dev"),
    _s("w-d10", "придумай текст ответа клиенту, вежливо", "draft", split="dev", prior=True),
    # transformation
    _s("t-d01", "перепиши короче", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d02", "сделай это таблицей", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d03", "преврати в маркированный список", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d04", "перефразируй другими словами", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d05", "сожми в один абзац", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d06", "переведи этот ответ в пункты", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d07", "сократи до трёх строк", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d08", "make it a table", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d09", "расставь по разделам, ничего не меняй", "transformation", split="dev", prior=True, continuation="format"),
    _s("t-d10", "перепиши официальным стилем", "transformation", split="dev", prior=True, continuation="format"),
    # edms_search
    _s("e-d01", "найди в СЭД входящие от ООО «Гамма» за март", "edms_search", split="dev"),
    _s("e-d02", "покажи последние документы в СЭД", "edms_search", split="dev"),
    _s("e-d03", "найди приказ 51-ОД", "edms_search", split="dev"),
    _s("e-d04", "у кого на исполнении задача по этому договору?", "edms_search", split="dev", prior=True),
    _s("e-d05", "поищи в Канцлере заявления сотрудников", "edms_search", split="dev"),
    _s("e-d06", "какие документы ждут согласования?", "edms_search", split="dev"),
    _s("e-d07", "найди карточку контрагента по УНП", "edms_search", split="dev"),
    _s("e-d08", "show recent documents in the EDMS", "edms_search", split="dev"),
    _s("e-d09", "есть ли в системе поручение по этому письму?", "edms_search", split="dev", prior=True),
    _s("e-d10", "найди входящее письмо от банка за прошлую неделю", "edms_search", split="dev"),
    # conversation
    _s("v-d01", "привет", "conversation", split="dev"),
    _s("v-d02", "спасибо!", "conversation", split="dev", prior=True),
    _s("v-d03", "как дела?", "conversation", split="dev", prior=True),
    _s("v-d04", "продолжай", "conversation", split="dev", prior=True),
    _s("v-d05", "дальше", "conversation", split="dev", prior=True),
    _s("v-d06", "твой ход", "conversation", split="dev", prior=True),
    _s("v-d07", "добрый день, коллеги", "conversation", split="dev"),
    _s("v-d08", "ладно, понял", "conversation", split="dev", prior=True),
    _s("v-d09", "пока", "conversation", split="dev", prior=True),
    _s("v-d10", "thanks, that's all", "conversation", split="dev", prior=True),
    # complaint
    _s("f-d01", "ты не то ответил", "complaint", split="dev", prior=True),
    _s("f-d02", "да что ты заладил одно и то же", "complaint", split="dev", prior=True),
    _s("f-d03", "это не то, что я просил", "complaint", split="dev", prior=True),
    _s("f-d04", "почему ты повторяешь прошлый ответ?", "complaint", split="dev", prior=True),
    _s("f-d05", "мне не нравится этот ответ", "complaint", split="dev", prior=True),
    _s("f-d06", "ты меня не понял", "complaint", split="dev", prior=True),
    _s("f-d07", "опять общие слова вместо дела", "complaint", split="dev", prior=True),
    _s("f-d08", "that's not what I asked", "complaint", split="dev", prior=True),
    _s("f-d09", "я просил анализ, а не список фактов", "complaint", split="dev", prior=True, files=True),
    _s("f-d10", "ну это же совсем не по документу", "complaint", split="dev", prior=True, files=True),
    # meta_question
    _s("m-d01", "почему ты так решил?", "meta_question", split="dev", prior=True),
    _s("m-d02", "откуда ты взял эти цифры?", "meta_question", split="dev", prior=True),
    _s("m-d03", "какой файл ты использовал?", "meta_question", split="dev", prior=True, files=True),
    _s("m-d04", "почему ты назвал колонки именно так?", "meta_question", split="dev", prior=True),
    _s("m-d05", "на чём основан твой вывод?", "meta_question", split="dev", prior=True),
    _s("m-d06", "ты сослался на документ, на какой именно?", "meta_question", split="dev", prior=True, files=True),
    _s("m-d07", "почему ты не обратился ко мне по имени?", "meta_question", split="dev", prior=True),
    _s("m-d08", "which source did you use for the dates?", "meta_question", split="dev", prior=True),
    _s("m-d09", "как ты это посчитал?", "meta_question", split="dev", prior=True),
    _s("m-d10", "что ты имел в виду в прошлом ответе?", "meta_question", split="dev", prior=True),
    # general_task
    _s("g-d01", "сколько дней в 2026 году?", "general_task", split="dev"),
    _s("g-d02", "объясни, что такое RLS в PostgreSQL", "general_task", split="dev"),
    _s("g-d03", "напиши функцию на Python для сортировки", "general_task", split="dev"),
    _s("g-d04", "что такое инфляция?", "general_task", split="dev"),
    _s("g-d05", "разбери мой код: items.pop(i) в цикле", "general_task", split="dev", prior=True, files=True),
    _s("g-d06", "переведи слово «договор» на английский", "general_task", split="dev"),
    _s("g-d07", "как посчитать НДС 20%?", "general_task", split="dev"),
    _s("g-d08", "explain the difference between TCP and UDP", "general_task", split="dev"),
    _s("g-d09", "придумай название для проекта", "general_task", split="dev"),
    _s("g-d10", "какое сегодня число?", "general_task", split="dev", prior=True),
)

# --- test: 40 (acceptance; never tuned against) ------------------------------

TASK_CLASS_TEST: tuple[TaskClassSample, ...] = (
    _s("x-t01", "напиши номер и дату акта", "extraction", split="test", prior=True, files=True),
    _s("x-t02", "какой адрес поставщика в документе?", "extraction", split="test", attachments=1),
    _s("x-t03", "сколько позиций в спецификации?", "extraction", split="test", attachments=1),
    _s("x-t04", "номер заявки, пожалуйста", "extraction", split="test", prior=True, files=True),
    _s("r-t01", "о чем этот договор, коротко", "retelling", split="test", attachments=1),
    _s("r-t02", "сделай краткий обзор документа", "retelling", split="test", attachments=1),
    _s("r-t03", "перескажи содержание акта", "retelling", split="test", prior=True, files=True),
    _s("a-t01", "проверь договор на риски и дай советы", "analysis", split="test", attachments=1),
    _s("a-t02", "что стоит исправить в соглашении?", "analysis", split="test", attachments=1),
    _s("a-t03", "проанализируй риски по этому контракту", "analysis", split="test", prior=True, files=True),
    _s("a-t04", "есть ли в документе спорные условия?", "analysis", split="test", attachments=1),
    _s("l-t01", "проверь, законно ли условие о штрафе", "legal_check", split="test", attachments=1),
    _s("l-t02", "соответствует ли акт требованиям законодательства?", "legal_check", split="test", attachments=1),
    _s("l-t03", "есть ли в договоре нарушения закона?", "legal_check", split="test", prior=True, files=True),
    _s("c-t01", "сравни оба файла по срокам и сумме", "comparison", split="test", prior=True, files=True),
    _s("c-t02", "чем эти договоры различаются?", "comparison", split="test", attachments=2),
    _s("c-t03", "покажи, что общего и чем отличаются документы", "comparison", split="test", attachments=2),
    _s("w-t01", "составь проект письма в министерство", "draft", split="test"),
    _s("w-t02", "напиши ответ на запрос с пояснениями", "draft", split="test", attachments=1),
    _s("w-t03", "подготовь текст договора оказания услуг", "draft", split="test"),
    _s("w-t04", "draft a short email declining the offer", "draft", split="test"),
    _s("t-t01", "переформатируй в список", "transformation", split="test", prior=True, continuation="format"),
    _s("t-t02", "изложи то же самое проще", "transformation", split="test", prior=True, continuation="format"),
    _s("t-t03", "переделай текст в таблицу", "transformation", split="test", prior=True, continuation="format"),
    _s("e-t01", "покажи мои задачи в СЭД", "edms_search", split="test"),
    _s("e-t02", "найди договоры с ООО «Вектор»", "edms_search", split="test"),
    _s("e-t03", "какие исходящие сегодня зарегистрированы?", "edms_search", split="test"),
    _s("e-t04", "search the EDMS for the approval sheet", "edms_search", split="test"),
    _s("v-t01", "отлично, спасибо большое", "conversation", split="test", prior=True),
    _s("v-t02", "ну что, поехали", "conversation", split="test", prior=True),
    _s("v-t03", "до связи", "conversation", split="test", prior=True),
    _s("f-t01", "ты ответил не на мой вопрос", "complaint", split="test", prior=True),
    _s("f-t02", "хватит воды, по делу", "complaint", split="test", prior=True),
    _s("f-t03", "это вообще не то", "complaint", split="test", prior=True),
    _s("m-t01", "откуда эта формулировка?", "meta_question", split="test", prior=True),
    _s("m-t02", "почему в ответе другая сумма, чем в файле?", "meta_question", split="test", prior=True, files=True),
    _s("m-t03", "на какие пункты ты опирался?", "meta_question", split="test", prior=True, files=True),
    _s("g-t01", "посчитай 15% от 2400", "general_task", split="test"),
    _s("g-t02", "что означает аббревиатура СЭД?", "general_task", split="test"),
    _s("g-t03", "напиши стих про осень", "general_task", split="test"),
)

TASK_CLASS_SAMPLES: tuple[TaskClassSample, ...] = TASK_CLASS_DEV + TASK_CLASS_TEST


def samples_for(split: TaskClassSplit) -> tuple[TaskClassSample, ...]:
    if split == "dev":
        return TASK_CLASS_DEV
    return TASK_CLASS_TEST


__all__ = [
    "TASK_CLASS_ACCEPTANCE_ACCURACY",
    "TASK_CLASS_DEV",
    "TASK_CLASS_SAMPLES",
    "TASK_CLASS_TEST",
    "TaskClassSample",
    "TaskClassSplit",
    "samples_for",
]
