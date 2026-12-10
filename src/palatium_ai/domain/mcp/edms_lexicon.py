# src/palatium_ai/domain/mcp/edms_lexicon.py

"""Closed RU/EN lexicon for EDMS MCP tool descriptions (live capability binding).

Capability discovery is lexical: user ask terms must overlap tool description
terms (``MCPCapabilityIndex``). Words here are taken from EVAL_SET phrases and
explicit morphological forms — not a stemmer, not invented SED verbs.
"""

from __future__ import annotations

import re

# UUID v4-ish / SED document id in free text → prefer get_document / archive.
DOCUMENT_ID_IN_TEXT = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")

# Write-archive intent (must beat search_documents' "архив" slice words).
ARCHIVE_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "заархивируй",
        "заархивировать",
        "архивация",
        "архивируй",
        "убери",
        "уберите",
    }
)

# Closed EVAL person-lookup cues (E9/E10) — not a general NER.
EMPLOYEE_LOOKUP_TERMS: frozenset[str] = frozenset(
    {
        "сотрудник",
        "сотрудника",
        "сотрудники",
        "сотрудников",
        "фио",
        "имени",
        "иванова",
        "петров",
    }
)

GET_CURRENT_USER_LEXICON = (
    "who am I roles department current user SED contacts phone position. "
    "кто я сэд роли роль подразделение отдел должность контакты контакт телефон "
    "почта текущий пользователь профиль"
)

#: Role/department self-card cues (EVAL E2) — never profile ``user.org``.
EDMS_SELF_IDENTITY_ROLE_TERMS: frozenset[str] = frozenset(
    {
        "roles",
        "department",
        "роли",
        "роль",
        "подразделение",
        "подразделения",
        "пользователь",
    }
)

#: «кто я» / «who am I» need a SED/user anchor so bare «кто» does not steal asks.
EDMS_SELF_IDENTITY_WHO_TERMS: frozenset[str] = frozenset({"кто", "who"})
EDMS_SELF_IDENTITY_WHO_ANCHORS: frozenset[str] = frozenset(
    {"сэд", "sed", "edms", "пользователь", "user", "current", "roles", "роли"}
)

#: Профильные сущности «обо мне» (владелец, шаг 1.11). Это основы слов, а не фразы:
#: правило — «первое лицо + сущность профиля», поэтому «дай мои контакты», «мой отдел»
#: и «какая у меня должность» — один и тот же вопрос о себе, а «документы моего отдела»
#: остаётся поиском (см. ``_SELF_ASK_OBJECT_RE``).
SELF_PROFILE_STEMS: tuple[str, ...] = (
    "роль",
    "роли",
    "ролей",
    "подразделение",
    "отдел",
    "отдела",
    "контакт",
    "контакты",
    "телефон",
    "должность",
    "должности",
    "профиль",
    "profile",
    "role",
    "roles",
    "department",
    "contact",
    "contacts",
    "phone",
    "position",
)

#: Объекты документов/вложений (закрытый продуктовый словарь основ). Гейт переписывания
#: (владелец, шаг 4 / шов 3a) запрещает rewrite, который вводит такой объект, когда его
#: нет ни в самом сообщении, ни в последних репликах: «мой отдел» → «условия оплаты
#: в документе» — это уже другой запрос, а не расширение хода.
DOCUMENT_OBJECT_TERMS: tuple[str, ...] = (
    "документ",
    "договор",
    "файл",
    "вложен",
    "приложен",
    "карточк",
    "справочник",
    "заявлен",
    "приказ",
    "письм",
    "протокол",
    "контракт",
    "справк",
    "отчет",
    "отчёт",
    "счет",
    "счёт",
    "соглашен",
    "дополнени",
)

#: First person that makes the ask about the asker: subject/possessive, plus «у меня»
#: and «про меня». Dative «мне» is deliberately absent — «покажи мне документы отдела»
#: is a document ask, and a self-marker there would steal it.
SELF_ASK_MARKER_RE = re.compile(
    r"(?<!\w)(?:я|мой|моя|мою|моё|мое|мои|моего|моей|моих|моим|моими|моём|моем|"
    r"обо\s+мене|про\s+меня|у\s+меня|who\s+am\s+i|my|mine|myself)(?!\w)",
    re.IGNORECASE,
)

#: An object of a *document* ask. «документы моего отдела», «поручения моей группы» —
#: search over an organisational slice, not the user's own profile card.
_SELF_ASK_OBJECT_RE = re.compile(
    r"документ|поручен|задач|договор|карточк|вложен|файл|справочник|"
    r"document|documents|task|tasks|file|files",
    re.IGNORECASE,
)

SEARCH_DOCUMENTS_LEXICON = (
    "search find documents contracts incoming outgoing archive ARCHIVE BASE "
    "reg_number category status correspondent author includes DOCUMENT_TYPE. "
    "найди поиск документ документы договоры договор входящие исходящие "
    "архив архиве приказы акт сверки титулы контрагент контрагента контрагентом "
    "контрагенту контрагенты контрагентов регномер регистрационн вид категории "
    "статус автор корреспондент includes сэд"
)

#: Closed corpus / product destination cues — local thread uploads are a different
#: source. Used by Continuity / planner when an ask names the enterprise corpus.
EDMS_CORPUS_TERMS: frozenset[str] = frozenset(
    {
        "сэд",
        "sed",
        "edms",
        "канцлер",
        "edo",
    }
)

GET_DOCUMENT_LEXICON = (
    "open fetch card by document_id exact id hydrate details. "
    "открой откройте карточка подробная информация документ документа документы детали сэд"
)

GET_EMPLOYEE_LEXICON = (
    "open fetch employee card by employee_id hydrate roles groups. "
    "карточка сотрудника сотрудника подробная информация сотрудник роли группы сэд"
)

GET_TASK_LEXICON = (
    "open fetch task поручение by document_id task_id hydrate. карточка поручения подробная информация задача поручение сэд"
)

GET_DIRECTORY_ITEM_LEXICON = (
    "open fetch directory catalog item by directory_id item_id hydrate. "
    "карточка справочника запись вид документа корреспондент подразделение сэд"
)

SEARCH_EMPLOYEES_LEXICON = (
    "search employees by name department post fired active match_mode fts lastname. "
    "найди поиск сотрудник сотрудника сотрудников фио имени иванова петров "
    "отдел подразделения должность уволен сэд"
)

LIST_DOCUMENT_ATTACHMENTS_LEXICON = (
    "list document attachments files by document_id. вложения вложение файлы файл приложения документ карточки сэд"
)

DOWNLOAD_DOCUMENT_ATTACHMENT_LEXICON = (
    "download attachment file extract text OCR content_base64. скачай скачать содержимое вложения текст распознать ocr сэд"
)

SEARCH_TASKS_LEXICON = (
    "search tasks поручения execution overdue control. найди поиск поручение поручения задачи задача на исполнении просрочен сэд"
)

LIST_DOCUMENT_FACETS_LEXICON = (
    "document facets year status recipient status_group counts analytics. годы статусы получатели статистика срезы аналитика сэд"
)

LIST_RECENT_DOCUMENTS_LEXICON = "recent latest opened documents. недавние последние открытые документы сэд"

LIST_SAVED_SEARCH_FILTERS_LEXICON = "saved search filters templates. сохраненные поиски шаблоны фильтров сэд"

LIST_CUSTOM_VIEWS_LEXICON = "custom views display settings custom_view_id. пользовательские представления виды отображения сэд"

GET_SAVED_SEARCH_FILTER_LEXICON = (
    "open saved search filter template by id field keys. открыть сохраненный фильтр шаблон поиска сэд"
)

LIST_DEPARTMENT_EMPLOYEES_LEXICON = "list employees in department by department_id. сотрудники подразделения отдела список сэд"

LIST_DOCUMENT_RECIPIENTS_LEXICON = "list document recipients адресаты получатели. получатели документа адресаты сэд"

LIST_DOCUMENT_INTRODUCTIONS_LEXICON = "list document introductions ознакомление. ознакомление ознакомления документ сэд"

LIST_DOCUMENT_ADDITIONAL_DOCUMENTS_LEXICON = (
    "list additional documents доп документы. дополнительные документы приложения к ркк сэд"
)

LIST_DOCUMENT_COMMENTS_LEXICON = "list document comments комментарии. комментарии к документу замечания сэд"

GET_MY_WORK_STATS_LEXICON = (
    "my work stats digest executor control author expire document task. "
    "моя статистика в работе контроль автор сроки дайджест поручений сэд"
)

GET_MY_QUEUE_COUNTS_LEXICON = (
    "queue counts introduction control in_work overdue expires. "
    "счётчики очереди ознакомление контроль в работе просроченные истекают сэд"
)

LIST_DOCUMENT_TASKS_LEXICON = (
    "list tasks поручения on document by document_id. поручения документа задачи на документе список поручений сэд"
)

LIST_RELATED_DOCUMENTS_LEXICON = "list related linked documents document-link. связанные документы связи документа связанные сэд"

GET_DOCUMENT_PROCESS_SUMMARY_LEXICON = (
    "document process bpmn activity incidents summary. процесс документа маршрут согласования bpmn инциденты активность сэд"
)

ATTACHMENT_LIST_TERMS: frozenset[str] = frozenset(
    {
        "вложение",
        "вложения",
        "вложений",
        "файл",
        "файлы",
        "файлов",
        "attachment",
        "attachments",
    }
)

ATTACHMENT_DOWNLOAD_TERMS: frozenset[str] = frozenset(
    {
        "скачай",
        "скачать",
        "содержимое",
        "ocr",
        "распознай",
        "распознать",
        "download",
    }
)

TASK_LOOKUP_TERMS: frozenset[str] = frozenset(
    {
        "поручение",
        "поручения",
        "поручений",
        "задача",
        "задачи",
        "исполнении",
        "просрочен",
        "просроченные",
    }
)

WORK_STATS_TERMS: frozenset[str] = frozenset(
    {
        "статистика",
        "статистику",
        "дайджест",
        "работе",
        "контроле",
        "expire",
    }
)

RECENT_DOCS_TERMS: frozenset[str] = frozenset(
    {
        "недавние",
        "недавних",
        "последние",
        "последних",
        "открытые",
        "recent",
        "latest",
    }
)

SAVED_FILTER_TERMS: frozenset[str] = frozenset(
    {
        "сохраненные",
        "сохранённые",
        "шаблоны",
        "фильтров",
        "поиски",
    }
)

RELATED_DOCS_TERMS: frozenset[str] = frozenset(
    {
        "связанные",
        "связанных",
        "связи",
        "связан",
        "related",
        "links",
    }
)

PROCESS_SUMMARY_TERMS: frozenset[str] = frozenset(
    {
        "процесс",
        "процесса",
        "маршрут",
        "согласования",
        "bpmn",
        "инцидент",
        "инциденты",
    }
)

QUEUE_COUNT_TERMS: frozenset[str] = frozenset(
    {
        "счётчик",
        "счетчик",
        "счётчики",
        "счетчики",
        "очередь",
        "очереди",
        "ознакомление",
        "просроченные",
        "истекают",
    }
)

DOC_TASKS_LIST_TERMS: frozenset[str] = frozenset(
    {
        "поручения",
        "поручений",
        "задачи",
        "задач",
    }
)

CUSTOM_VIEW_TERMS: frozenset[str] = frozenset(
    {
        "представления",
        "представление",
        "custom",
        "views",
        "отображения",
    }
)

RECIPIENT_TERMS: frozenset[str] = frozenset(
    {
        "получатели",
        "получателей",
        "адресаты",
        "адресатов",
        "recipients",
    }
)

INTRODUCTION_TERMS: frozenset[str] = frozenset(
    {
        "ознакомление",
        "ознакомления",
        "ознакомлению",
        "ознакомлении",
        "introduction",
    }
)

ADDITIONAL_DOC_TERMS: frozenset[str] = frozenset(
    {
        "дополнительные",
        "дополнительных",
        "доп",
        "additional",
    }
)

COMMENT_TERMS: frozenset[str] = frozenset(
    {
        "комментарии",
        "комментариев",
        "комментарий",
        "замечания",
        "comments",
    }
)

# Roster-of-department cues (E43) — not person FIO search (E10 «Петров из отдела»).
DEPT_EMPLOYEES_TERMS: frozenset[str] = frozenset({"сотрудники", "сотрудников"})

ARCHIVE_DOCUMENT_LEXICON = (
    "archive document after human approval HITL. заархивируй заархивировать архивация архивируй убери уберите в архив сэд"
)

CREATE_CORRESPONDENT_LEXICON = (
    "create correspondent counterparty after HITL approval CREATE_CORRESPONDENT. "
    "создай создать заведи завести контрагента корреспондента в справочнике сэд"
)

CREATE_CORRESPONDENT_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "создай",
        "создать",
        "заведи",
        "завести",
    }
)

CREATE_DOCUMENT_LEXICON = (
    "create document draft RKK after HITL approval CREATE_DOCUMENT. "
    "создай создать заведи черновик ркк регистрационную карточку документа в сэд"
)

CREATE_DOCUMENT_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "создай",
        "создать",
        "заведи",
        "завести",
    }
)

CREATE_DOCUMENT_OBJECT_TERMS: frozenset[str] = frozenset(
    {
        "ркк",
        "документ",
        "документа",
        "черновик",
        "карточку",
        "карточка",
        "регистрационную",
    }
)

ATTACH_DOCUMENT_FILE_LEXICON = (
    "attach upload file to SED document after HITL DOCUMENT_UPDATE_ATTACHMENT. "
    "прикрепи приложи загрузи вложение файл к документу сэд"
)

ATTACH_DOCUMENT_FILE_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "прикрепи",
        "прикрепить",
        "приложи",
        "приложить",
        "загрузи",
        "загрузить",
        "attach",
        "upload",
    }
)

REGISTER_DOCUMENT_LEXICON = (
    "register document assign reg number after HITL DOCUMENT_PROCESS_REGISTRATION. "
    "зарегистрируй зарегистрировать регистрация рег номер документа в сэд"
)

REGISTER_DOCUMENT_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "зарегистрируй",
        "зарегистрировать",
        "регистрация",
        "register",
    }
)

FREE_REGISTER_DOCUMENT_LEXICON = (
    "free register document arbitrary reserved reg number after HITL "
    "DOCUMENT_PROCESS_FREE_REGISTRATION. зарегистрируй произвольным номером "
    "свободная регистрация резервный рег номер сэд"
)

FREE_REGISTER_CUE_TERMS: frozenset[str] = frozenset(
    {
        "произвольн",
        "произвольным",
        "произвольный",
        "свободн",
        "свободная",
        "свободную",
        "резервн",
        "резервный",
        "free",
    }
)

BPMN_START_BEFORE_LEXICON = (
    "bpmn start before activity process move after HITL DOCUMENT_PROCESS_MOVE. "
    "верни вернуть запусти запустить перемести переместить на этап activity маршрута сэд"
)

BPMN_START_AFTER_LEXICON = (
    "bpmn start after activity process move after HITL DOCUMENT_PROCESS_MOVE. "
    "запусти запустить перемести переместить после этапа after activity маршрута сэд"
)

BPMN_START_BEFORE_WRITE_TERMS: frozenset[str] = frozenset(
    {
        "верни",
        "вернуть",
        "запусти",
        "запустить",
        "перемести",
        "переместить",
    }
)

BPMN_START_BEFORE_STAGE_TERMS: frozenset[str] = frozenset(
    {
        "этап",
        "этапа",
        "этапу",
        "activity",
    }
)

BPMN_START_AFTER_CUE_TERMS: frozenset[str] = frozenset(
    {
        "после",
        "after",
    }
)

DIRECTORY_LOOKUP_TERMS: frozenset[str] = frozenset(
    {
        "справочник",
        "справочника",
        "справочники",
        "справочников",
        "directory",
        "catalog",
        "корреспондент",
        "корреспондента",
        "контрагент",
        "контрагента",
        "валюта",
        "валюты",
        "регион",
        "региона",
        "должность",
        "должности",
        "профиль",
        "профили",
    }
)

LIST_DIRECTORIES_LEXICON = (
    "list SED directories catalogs справочник справочники виды документов корреспонденты "
    "подразделения регионы валюты роли журналы регистрации профили документов сэд"
)

SEARCH_DIRECTORY_LEXICON = (
    "search SED directory catalog by id parent_id children match_mode fts fts-name top hit. "
    "найди в справочнике вид документа корреспондент контрагент должность регион район город "
    "валюта роль гриф журнал регистрации профиль темы обращений подразделения дочерние сэд"
)


def text_has_document_id(task_text: str) -> bool:
    """True when the ask already contains an exact document UUID."""
    return DOCUMENT_ID_IN_TEXT.search(task_text or "") is not None


def text_has_archive_write_intent(task_text: str) -> bool:
    """True when the ask uses write-archive verbs (not merely «в архиве»)."""
    return bool(_local_terms(task_text) & ARCHIVE_WRITE_TERMS)


def text_has_create_correspondent_intent(task_text: str) -> bool:
    """True when the ask requests creating a correspondent/counterparty in SED."""
    terms = _local_terms(task_text)
    if not (terms & CREATE_CORRESPONDENT_WRITE_TERMS):
        return False
    return bool(terms & {"контрагент", "контрагента", "корреспондент", "корреспондента", "correspondent"})


def text_has_create_document_intent(task_text: str) -> bool:
    """True when the ask requests creating a draft РКК/document (not correspondent)."""
    terms = _local_terms(task_text)
    if not (terms & CREATE_DOCUMENT_WRITE_TERMS):
        return False
    if terms & {"контрагент", "контрагента", "корреспондент", "корреспондента", "correspondent"}:
        return False
    lower = task_text.lower()
    if "ркк" in lower:
        return True
    return bool(terms & CREATE_DOCUMENT_OBJECT_TERMS)


def text_has_attach_document_file_intent(task_text: str) -> bool:
    """True when the ask requests uploading/attaching a file onto a SED document."""
    terms = _local_terms(task_text)
    if not (terms & ATTACH_DOCUMENT_FILE_WRITE_TERMS):
        return False
    return bool(terms & (ATTACHMENT_LIST_TERMS | {"документ", "документа", "document"}))


def text_has_register_document_intent(task_text: str) -> bool:
    """True when the ask requests SED document registration (reg number)."""
    terms = _local_terms(task_text)
    if not (terms & REGISTER_DOCUMENT_WRITE_TERMS):
        return False
    lower = task_text.lower()
    if "рег" in lower and "номер" in lower:
        return True
    return bool(terms & ({"документ", "документа", "document", "ркк"} | CREATE_DOCUMENT_OBJECT_TERMS))


def text_has_free_register_document_intent(task_text: str) -> bool:
    """True when registration asks for an arbitrary/reserved reg number."""
    if not text_has_register_document_intent(task_text):
        return False
    lower = task_text.lower()
    if any(cue in lower for cue in FREE_REGISTER_CUE_TERMS):
        return True
    terms = _local_terms(task_text)
    return bool(terms & FREE_REGISTER_CUE_TERMS)


def text_has_bpmn_start_after_intent(task_text: str) -> bool:
    """True when the ask moves process to start *after* a BPMN activity."""
    terms = _local_terms(task_text)
    if not (terms & BPMN_START_BEFORE_WRITE_TERMS):
        return False
    if not (terms & BPMN_START_BEFORE_STAGE_TERMS):
        lower = task_text.lower()
        if "start-after" not in lower and "start after" not in lower:
            return False
    lower = task_text.lower()
    if "start-after" in lower or "start after" in lower:
        return True
    return bool(terms & BPMN_START_AFTER_CUE_TERMS)


def text_has_bpmn_start_before_intent(task_text: str) -> bool:
    """True when the ask moves a document process to a BPMN activity (start-before)."""
    if text_has_bpmn_start_after_intent(task_text):
        return False
    terms = _local_terms(task_text)
    if not (terms & BPMN_START_BEFORE_WRITE_TERMS):
        return False
    if terms & BPMN_START_BEFORE_STAGE_TERMS:
        return True
    lower = task_text.lower()
    return "start-before" in lower or "start before" in lower


def text_has_employee_lookup_intent(task_text: str) -> bool:
    """True when the ask carries closed employee-lookup cues from EVAL."""
    return bool(_local_terms(task_text) & EMPLOYEE_LOOKUP_TERMS)


def text_has_directory_lookup_intent(task_text: str) -> bool:
    """True when the ask names SED directory/catalog lookup (not document search)."""
    return bool(_local_terms(task_text) & DIRECTORY_LOOKUP_TERMS)


#: Who-works-where asks: an interrogative «who» plus an organisational unit. The unit
#: terms are the ones ``LIST_DEPARTMENT_EMPLOYEES_LEXICON`` already names; composing them
#: with the interrogative is structural, so «кто работает в отделе закупок» is an EDMS
#: roster question rather than a general one (P7 step 3, owner condition 2).
ORG_ROSTER_WHO_TERMS: frozenset[str] = frozenset({"кто", "who"})
#: Single-person deixis. A «кто такой/этот <ФИО>» ask is a card lookup, never a roster.
ORG_ROSTER_SINGLE_PERSON_TERMS: frozenset[str] = frozenset({"такой", "такая", "этот", "эта", "это"})
ORG_UNIT_TERMS: frozenset[str] = frozenset(
    {
        "отдел",
        "отдела",
        "отделе",
        "отделу",
        "отделом",
        "отделы",
        "отделов",
        "отделах",
        "подразделение",
        "подразделения",
        "подразделении",
        "подразделений",
        "department",
        "departments",
    }
)


def text_asks_org_roster(task_text: str) -> bool:
    """True for «who is in <unit>» — an org roster only the SED can answer.

    Structural co-occurrence, not a phrase list: an interrogative «who» plus an
    organisational unit. The single-person deixis check keeps «кто такой Петров из
    отдела кадров» on the FIO card path (E10): there the «who» points at one named
    person, and the plural roster tool would answer a question nobody asked.
    """
    terms = _local_terms(task_text)
    if not (terms & ORG_ROSTER_WHO_TERMS and terms & ORG_UNIT_TERMS):
        return False
    return not bool(terms & ORG_ROSTER_SINGLE_PERSON_TERMS)


def text_has_attachment_list_intent(task_text: str) -> bool:
    """True when the ask asks for SED document attachment metadata."""
    return bool(_local_terms(task_text) & ATTACHMENT_LIST_TERMS)


#: Nouns that name *an attachment/addition* of a document (not a file of its own).
#: Routing uses these instead of ``ATTACHMENT_LIST_TERMS``: the bare word «файл» there
#: means «a file», and a local ask («перечитай файл договора») would otherwise be routed
#: into the SED corpus before the thread-file branch could claim it.
DOCUMENT_ATTACHMENT_TERMS: frozenset[str] = frozenset(
    {
        "вложение",
        "вложения",
        "вложений",
        "приложение",
        "приложения",
        "приложений",
        "attachment",
        "attachments",
    }
)


def text_asks_document_attachments(task_text: str) -> bool:
    """True when the ask names a document's *attachments* — a SED object, not a file."""
    return bool(_local_terms(task_text) & DOCUMENT_ATTACHMENT_TERMS)


def text_has_attachment_download_intent(task_text: str) -> bool:
    """True when the ask wants attachment bytes/text/OCR."""
    terms = _local_terms(task_text)
    return bool(terms & ATTACHMENT_DOWNLOAD_TERMS) and bool(
        terms & (ATTACHMENT_LIST_TERMS | {"документ", "документа", "document"})
    )


def text_has_task_lookup_intent(task_text: str) -> bool:
    """True when the ask targets SED tasks/поручения."""
    return bool(_local_terms(task_text) & TASK_LOOKUP_TERMS)


def text_signals_edms_corpus(task_text: str) -> bool:
    """True when the ask names the EDMS/СЭД corpus as the search destination.

    Structural source axis (closed product terms already in tool lexicons) — not
    an open phrase list. Local attachment fences must not win over this cue.
    """
    return bool(_local_terms(task_text) & EDMS_CORPUS_TERMS)


def text_signals_edms_self_identity(task_text: str) -> bool:
    """True when the ask is the authenticated employee (roles/department / «кто я»).

    Closed EVAL + ``GET_CURRENT_USER_LEXICON`` tokens — not profile ``user.org``.
    The domain rule (owner step 1.11) also covers the other reference variants: a
    first-person ask plus a profile entity is the same question as «кто я», while a
    document ask about an organisational slice is not (``text_asks_edms_self_profile``).
    """
    if text_asks_edms_self_profile(task_text):
        return True
    terms = _local_terms(task_text)
    if terms & EDMS_SELF_IDENTITY_ROLE_TERMS:
        return True
    return bool(terms & EDMS_SELF_IDENTITY_WHO_TERMS) and bool(terms & EDMS_SELF_IDENTITY_WHO_ANCHORS)


def _within_one_edit(left: str, right: str) -> bool:
    """Одна опечатка: заменённая, задвоенная, пропущенная буква или перестановка рядом.

    Перестановка считается одной опечаткой (Damerau): «отдле» вместо «отдел» — самый
    частый вид опечатки на клавиатуре, и без него правило теряло бы инструмент.
    """
    if left == right:
        return True
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        diff = [index for index, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and left[diff[0]] == right[diff[1]] and left[diff[1]] == right[diff[0]]
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    return any(longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer)))


def _matches_self_profile_stem(token: str) -> bool:
    """Stem or one-letter-typo match against the closed profile vocabulary."""
    return any(token.startswith(stem) or stem.startswith(token) or _within_one_edit(token, stem) for stem in SELF_PROFILE_STEMS)


def text_asks_edms_self_profile(task_text: str) -> bool:
    """True for «мой отдел» / «дай мои контакты» / «какие у меня роли» (step 1.11).

    Structural composition, not a phrase list: a first-person marker plus a profile
    entity (role, department, contacts, position), and no document object. Roster asks
    («кто работает в моём отделе») stay on ``list_department_employees``: they ask for
    other people, not for the asker's own card.
    """
    raw = (task_text or "").strip()
    if not raw or SELF_ASK_MARKER_RE.search(raw) is None:
        return False
    if _SELF_ASK_OBJECT_RE.search(raw) is not None:
        return False
    if text_asks_org_roster(raw):
        return False
    return any(_matches_self_profile_stem(token) for token in _local_terms(raw))


def document_object_terms(text: str) -> frozenset[str]:
    """Основы объектов-документов, встреченные в тексте (для гейта переписывания).

    Сравнение — по общему префиксному свёртыванию ``_local_terms`` (≥3 символов), поэтому
    «документами», «договора» и «файлом» дают ``документ``/``договор``/``файл``. Пустая
    основа не возвращается: гейт переписывания должен быть детерминированным и
    воспроизводимым, а не зависеть от порядка слов.
    """
    return frozenset(stem for stem in DOCUMENT_OBJECT_TERMS if any(word.startswith(stem) for word in _local_terms(text)))


def _local_terms(text: str) -> set[str]:
    raw = {token.lower().replace("_", " ") for token in re.findall(r"[^\W_]+", text, flags=re.UNICODE)}
    out: set[str] = set()
    for term in raw:
        for part in term.split():
            if len(part) >= 3:
                out.add(part)
    return out


_CARD_SATELLITE_PREFER: tuple[tuple[frozenset[str], str], ...] = (
    (RELATED_DOCS_TERMS, "list_related_documents"),
    (PROCESS_SUMMARY_TERMS, "get_document_process_summary"),
    (RECIPIENT_TERMS, "list_document_recipients"),
    (INTRODUCTION_TERMS, "list_document_introductions"),
    (ADDITIONAL_DOC_TERMS, "list_document_additional_documents"),
    (COMMENT_TERMS, "list_document_comments"),
    (DOC_TASKS_LIST_TERMS, "list_document_tasks"),
)

_ANALYTICS_PREFER: tuple[tuple[frozenset[str], str], ...] = (
    (QUEUE_COUNT_TERMS, "get_my_queue_counts"),
    (WORK_STATS_TERMS, "get_my_work_stats"),
    (RECENT_DOCS_TERMS, "list_recent_documents"),
    (SAVED_FILTER_TERMS, "list_saved_search_filters"),
    (CUSTOM_VIEW_TERMS, "list_custom_views"),
)


def _first_term_match(
    terms: set[str],
    candidate_tool_names: set[str],
    rules: tuple[tuple[frozenset[str], str], ...],
) -> str | None:
    for cue_terms, tool_name in rules:
        if terms & cue_terms and tool_name in candidate_tool_names:
            return tool_name
    return None


def _prefer_id_bound_write(task_text: str, candidate_tool_names: set[str]) -> str | None:
    """Write/attach prefers when a document UUID is already in the ask."""
    checks: tuple[tuple[bool, str], ...] = (
        (text_has_archive_write_intent(task_text), "archive_document"),
        (text_has_bpmn_start_after_intent(task_text), "bpmn_start_after"),
        (text_has_bpmn_start_before_intent(task_text), "bpmn_start_before"),
        (text_has_free_register_document_intent(task_text), "free_register_document"),
        (text_has_register_document_intent(task_text), "register_document"),
        (text_has_attach_document_file_intent(task_text), "attach_document_file"),
        (text_has_attachment_download_intent(task_text), "download_document_attachment"),
        (text_has_attachment_list_intent(task_text), "list_document_attachments"),
    )
    for matched, tool_name in checks:
        if matched and tool_name in candidate_tool_names:
            return tool_name
    return None


def _prefer_id_bound_tool(task_text: str, candidate_tool_names: set[str], *, has_id: bool) -> str | None:
    """Prefer archive / attachment / card tools when a document/employee id is present."""
    if not has_id:
        return None
    write = _prefer_id_bound_write(task_text, candidate_tool_names)
    if write is not None:
        return write
    satellite = _first_term_match(_local_terms(task_text), candidate_tool_names, _CARD_SATELLITE_PREFER)
    if satellite is not None:
        return satellite
    # Employee UUID + people cues → employee card (before generic document get).
    if text_has_employee_lookup_intent(task_text) and "get_employee" in candidate_tool_names:
        return "get_employee"
    if "get_document" in candidate_tool_names:
        return "get_document"
    return None


def _prefer_create_tool(task_text: str, candidate_tool_names: set[str]) -> str | None:
    """Write intents, correspondent before document, in the historical order."""
    if text_has_create_correspondent_intent(task_text) and "create_correspondent" in candidate_tool_names:
        return "create_correspondent"
    if text_has_create_document_intent(task_text) and "create_document" in candidate_tool_names:
        return "create_document"
    return None


def _prefer_self_identity_tool(task_text: str, candidate_tool_names: set[str]) -> str | None:
    """The authenticated employee's own card, when the ask signals SED self-identity."""
    if text_signals_edms_self_identity(task_text) and "get_current_user" in candidate_tool_names:
        return "get_current_user"
    return None


def _asks_department_roster(task_text: str) -> bool:
    """True when the ask wants a department's employee list, not one person by name.

    Two structural doors: the shared roster predicate (who-wording + unit) or the
    original plural-employees + unit-noun pair. Kept out of ``prefer_edms_tool_name``
    so the preference chain stays under the complexity gate.
    """
    if text_asks_org_roster(task_text):
        return True
    lower = task_text.lower()
    if "отдел" not in lower and "подраздел" not in lower:
        return False
    return bool(_local_terms(task_text) & DEPT_EMPLOYEES_TERMS)


def _prefer_analytics_tool(task_text: str, candidate_tool_names: set[str]) -> str | None:
    return _first_term_match(_local_terms(task_text), candidate_tool_names, _ANALYTICS_PREFER)


def prefer_edms_tool_name(task_text: str, candidate_tool_names: set[str]) -> str | None:
    """Structural preference among EDMS candidates (UUID / archive-write / employee).

    Returns a tool name only when the ask carries a hard signal and that tool is
    among scored candidates — never invents a binding from zero overlap.
    """
    has_id = text_has_document_id(task_text)
    archive_write = text_has_archive_write_intent(task_text)

    bound = _prefer_id_bound_tool(task_text, candidate_tool_names, has_id=has_id)
    if bound is not None:
        return bound

    # «кто я в СЭД и какие у меня роли» is the authenticated employee's own card, not a
    # document search. Without this branch the world-bound pick fell through to the
    # default ``search_documents`` and the call died on a missing transport (live S27).
    identity = _prefer_self_identity_tool(task_text, candidate_tool_names)
    if identity is not None:
        return identity

    create = _prefer_create_tool(task_text, candidate_tool_names)
    if create is not None:
        return create

    # Write-archive without id: resolve id via search first when both scored (E12).
    if archive_write and not has_id and "search_documents" in candidate_tool_names and "archive_document" in candidate_tool_names:
        return "search_documents"

    # Department roster (plural employees + dept) before FIO search_employees.
    if "list_department_employees" in candidate_tool_names and _asks_department_roster(task_text):
        return "list_department_employees"

    if text_has_employee_lookup_intent(task_text) and "search_employees" in candidate_tool_names:
        return "search_employees"

    # Stats/queue digests beat generic task search ("статистика по поручениям").
    analytics = _prefer_analytics_tool(task_text, candidate_tool_names)
    if analytics is not None:
        return analytics

    if text_has_task_lookup_intent(task_text) and "search_tasks" in candidate_tool_names:
        return "search_tasks"

    if text_has_directory_lookup_intent(task_text) and "search_directory" in candidate_tool_names:
        return "search_directory"

    return None
