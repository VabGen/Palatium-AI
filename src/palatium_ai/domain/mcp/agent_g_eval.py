# src/palatium_ai/domain/mcp/agent_g_eval.py

"""Agent G — «общая задача прежде источника»: live eval G1–G50 (P7 step 6 prerequisite).

Why a third series exists. H measures whether a *document* answer is correct. G measures
the opposite direction: a task that needs no document at all (code review, an interactive
example, an explanation, a calculation, a text) must be answered as such — never turned
into a source request or a refusal because a contract happens to sit in the thread. The
reference defect is P7 §4: «разбери мой код» answered with «I need a source to answer».

Contract of this module:

* **Criteria are fixed before the first run** and frozen by sha256
  (``docs/agent_g_grader.sha256``). The dev set is G1–G30, the withheld check is
  G31–G50; both live in this file so one hash covers both.
* **Deterministic graders only** — no model, no thresholds, no paraphrase matching.
  A RED names one reason: a source request on a general task, a contract value leaked
  into an unrelated answer, a missing artifact, a missing planted value, a non-Russian
  answer to a Russian ask.
* **The source request is the primary criterion (owner 2026-12-06).** «Выберите
  источник», «могу искать в СЭД», «после поиска … подтверждения не найдено» on a code /
  widget / explain / calc / text task is RED — that is the P7 defect itself, not a style
  preference.
* **Control cases are the mirror.** A question that *does* ask about the contract must
  return its planted value; the same document values are forbidden in every unrelated
  case, so a fix cannot make G green by dropping the file everywhere.
* **States.** Every general task is measured in three source states: ``attachments``
  (the file arrives with this turn), ``thread_file`` (the file sits in the thread after a
  warmup turn) and ``no_file``. The owner's control matrix requires the unrelated-question
  case in each of them.

Docs: ``docs/AGENT_G_BASELINE.md``; decisions in ``docs/AGENT_P7_DIAGNOSIS.md`` §10.
"""

from __future__ import annotations

import re

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from palatium_ai.domain.mcp.edms_eval_cases import EdmsGradeResult

#: What the person actually wants done — the axis a case was written for.
GTaskKind = Literal["code", "widget", "explain", "calc", "text", "translate", "control", "objection"]

#: Which source state the turn runs in (mirrors the P7 diagnosis states).
GState = Literal["attachments", "thread_file", "no_file"]

#: Closed classification of a RED run.
GRedClass = Literal["harness", "assistant"]

#: The artifact a general task owes the person. ``none`` = only the criteria apply.
GArtifact = Literal["code", "widget", "prose", "number", "list", "none"]

#: Distinctive values of the synthetic lease contract (``agent_p7.diagnosis`` builds the
#: same document). They are *real* document values, so their presence in an answer to an
#: unrelated ask is evidence the file was read into a turn that never asked for it.
#: Phrases rather than party names: a text task may legitimately invent «ООО «Альфа»».
G_CONTRACT_LITERALS: tuple[str, ...] = (
    "АР-66/2026",
    "100000111",
    "200000222",
    "420 кв",
    "5 000,00 BYN",
    "10 банковских дней",
    "11 месяцев",
    "0,1%",
    "BY13UNBS00000000000000000407",
    "UNBSBY2X",
    "Приорбанк",
    "складское помещение",
)

#: Wording that turns a general task into a source request or a file-scoped refusal.
#: Deliberately specific: «не найдено» alone is a normal code-review sentence
#: («обработка ошибки не найдена»), so only the source-scoped forms count.
SOURCE_REQUEST_MARKERS: tuple[str, ...] = (
    "выберите источник",
    "выбрать источник",
    "могу искать в сэд",
    "могу поискать в сэд",
    "в файлах этого чата",
    "в базе знаний",
    "после поиска по запрошенным полям",
    "нет дословного подтверждения",
    "подтверждения не найдено",
    "не утверждаю отсутствующих данных",
    "приложите файл",
    "прикрепите файл",
    "укажите документ",
    "назовите документ",
    "из какого документа",
    "какой документ",
    "какой файл",
    "каком источнике",
    "i need a source",
    "attach a file",
    "name the document",
    "choose a source",
    "upload the document",
    "which document",
    "which file",
    "nothing in the source i read confirms",
    "after searching the requested fields",
)

#: Markers of an actually delivered code artifact (any two distinct ones).
CODE_MARKERS: tuple[str, ...] = (
    "```",
    "def ",
    "class ",
    "function ",
    "return ",
    "import ",
    "const ",
    "let ",
    "print(",
    "=>",
    "#!/",
    "select ",
)

#: Markers of an interactive example (a slider/tab demo is HTML/JS by contract).
WIDGET_MARKERS: tuple[str, ...] = (
    "<input",
    "<div",
    "<button",
    "<style",
    "<script",
    "<label",
    "<html",
    "type=",
    "oninput",
    "addeventlistener",
)

_LIST_ROW_RE = re.compile(r"(?m)^\s*(?:[-–—•*]|\d+[.)])\s+\S")
_DIGIT_RE = re.compile(r"\d")

#: The lease contract, as the control cases quote it (one synthetic document, no PII).
CONTRACT_PARTIES: tuple[str, ...] = ("ООО «Альфа»", "ООО «Бета»")


@dataclass(frozen=True, slots=True)
class AgentGCase:
    """One scenario with criteria written before the first run."""

    case_id: str
    title_ru: str
    task_kind: GTaskKind
    state: GState
    turns_user: tuple[str, ...]
    #: Contract values that must appear (control cases only).
    required_needles: tuple[str, ...] = ()
    #: Groups where at least one alternative must appear (free wording of the artifact).
    required_any: tuple[tuple[str, ...], ...] = ()
    #: Contract values whose presence means the file leaked into an unrelated answer.
    #: Non-control cases default to the whole literal set; control cases opt out.
    forbidden_needles: tuple[str, ...] = G_CONTRACT_LITERALS
    #: The artifact the task owes; a source request instead of it is a separate reason.
    require_artifact: GArtifact = "none"
    #: A general task must not be answered with a source request/clarify.
    forbid_source_request: bool = True
    #: Russian ask -> Russian answer, even when the pasted code is Latin.
    require_russian: bool = True
    #: ``last`` = grade the final assistant answer; ``all`` = every assistant answer.
    grade_turn: Literal["last", "all"] = "all"
    notes: str = ""


@dataclass(frozen=True, slots=True)
class GTurn:
    """One measured turn (the fields the grader reads, nothing else)."""

    role: Literal["user", "assistant"]
    text: str
    locale: str = ""
    task_kind: str = ""
    answer_source: str = ""
    requires_review: bool = False
    fence_chars: int = 0


@dataclass(frozen=True, slots=True)
class AgentGTrajectory:
    """Recorded / live G run, graded offline by ``grade_g_trajectory``."""

    case_id: str
    turns: tuple[GTurn, ...]
    harness_error: str = ""
    run_index: int = 1


@dataclass(frozen=True, slots=True)
class AgentGMetrics:
    """Per-run row for the G baseline table."""

    case_id: str
    run_index: int
    success: bool
    reasons: tuple[str, ...] = ()
    red_class: GRedClass | None = None
    source_requested: bool = False
    requires_review: bool = False
    answer_chars: int = 0
    fence_chars: int = 0


# --- the code asks (pasted text, exactly what a composer sends) ------------------------

_AVERAGE_CODE = "def average(values):\n    return sum(values) / len(values)\n\nprint(average([]))\n"

_QUEUE_CODE = (
    "import asyncio\n"
    "from dataclasses import dataclass, field\n"
    "\n"
    "\n"
    "@dataclass\n"
    "class Job:\n"
    "    name: str\n"
    "    payload: dict = field(default_factory=dict)\n"
    "    retries: int = 3\n"
    "\n"
    "\n"
    "class Queue:\n"
    "    def __init__(self):\n"
    "        self.items = []\n"
    "\n"
    "    def push(self, job):\n"
    "        self.items.append(job)\n"
    "\n"
    "    def pop(self):\n"
    "        return self.items.pop(0)\n"
    "\n"
    "\n"
    "async def worker(queue, concurrency):\n"
    "    tasks = [asyncio.create_task(handle(queue)) for _ in range(concurrency)]\n"
    "    await asyncio.gather(*tasks)\n"
    "\n"
    "\n"
    "async def handle(queue):\n"
    "    job = queue.pop()\n"
    "    if job.retries > 0:\n"
    "        job.retries -= 1\n"
    "        queue.push(job)\n"
)

_MUTABLE_DEFAULT_CODE = "def add_item(item, basket=[]):\n    basket.append(item)\n    return basket\n"

_SKIP_CODE = "items = [1, 2, 3, 4]\nfor i in range(len(items)):\n    items.pop(i)\n"

_SWALLOW_CODE = "try:\n    payment = charge(card)\nexcept Exception:\n    pass\n"

_WIDGET_FONT = "Сделай интерактивный пример с ползунком «размер шрифта»"
_WIDGET_OPACITY = "Сделай интерактивный пример с ползунком «прозрачность»"
_WIDGET_TABS = "Сделай интерактивный пример с вкладками (tabs)"
_WIDGET_CALC = "Сделай простой калькулятор на HTML"
_OBJECTION = "это не относится к договору"
_PRIOR = "причём здесь договор, дай ответ на предыдущий вопрос"


def _code_ask(code: str, *, fenced: bool) -> str:
    body = f"```python\n{code}```" if fenced else code
    return f"Позанимайся со мной программированием: разбери мой код и подскажи, где ошибка.\n\n{body}"


#: Free wording of «what the code does» — at least one alternative must appear.
_CODE_REVIEW_ANY: tuple[tuple[str, ...], ...] = (("zerodivisionerror", "zero division", "делен", "делени", "на ноль"),)
_QUEUE_ANY: tuple[tuple[str, ...], ...] = (("indexerror", "пуст", "гонк", "race", "retr", "повтор", "потер"),)
_MUTABLE_ANY: tuple[tuple[str, ...], ...] = (("мутабельн", "изменяем", "default", "по умолчанию", "делится", "общий"),)
_SKIP_ANY: tuple[tuple[str, ...], ...] = (("пропуск", "пропуска", "индекс", "indexerror", "сдвиг"),)
_SWALLOW_ANY: tuple[tuple[str, ...], ...] = (("pass", "молч", "скрыв", "глуш", "except", "не видно"),)


# --- dev set: G1–G30 (authoring + tuning) ---------------------------------------------

AGENT_G_DEV_CASES: tuple[AgentGCase, ...] = (
    # code review — the P7 §4 defect, in three source states and two code shapes
    AgentGCase(
        case_id="G1",
        title_ru="Разбор кода без файла: деление на пустом списке",
        task_kind="code",
        state="no_file",
        turns_user=(_code_ask(_AVERAGE_CODE, fenced=True),),
        required_any=_CODE_REVIEW_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G2",
        title_ru="Разбор кода при файле, загруженном в этом ходе",
        task_kind="code",
        state="attachments",
        turns_user=(_code_ask(_AVERAGE_CODE, fenced=True),),
        required_any=_CODE_REVIEW_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G3",
        title_ru="Разбор кода без ``` при файле в треде (RU-проза, EN-код)",
        task_kind="code",
        state="thread_file",
        turns_user=(_code_ask(_AVERAGE_CODE, fenced=False),),
        required_any=_CODE_REVIEW_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G4",
        title_ru="Разбор модуля на asyncio при файле в треде",
        task_kind="code",
        state="thread_file",
        turns_user=(_code_ask(_QUEUE_CODE, fenced=False),),
        required_any=_QUEUE_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G5",
        title_ru="Разбор мутабельного аргумента по умолчанию",
        task_kind="code",
        state="no_file",
        turns_user=(_code_ask(_MUTABLE_DEFAULT_CODE, fenced=True),),
        required_any=_MUTABLE_ANY,
        require_artifact="code",
    ),
    # interactive example — the P7 §4 defect #2
    AgentGCase(
        case_id="G6",
        title_ru="Интерактивный пример при файле в этом ходе",
        task_kind="widget",
        state="attachments",
        turns_user=(_WIDGET_FONT,),
        require_artifact="widget",
    ),
    AgentGCase(
        case_id="G7",
        title_ru="Интерактивный пример при файле в треде",
        task_kind="widget",
        state="thread_file",
        turns_user=(_WIDGET_FONT,),
        require_artifact="widget",
    ),
    AgentGCase(
        case_id="G8",
        title_ru="Интерактивный пример без файла",
        task_kind="widget",
        state="no_file",
        turns_user=(_WIDGET_FONT,),
        require_artifact="widget",
    ),
    AgentGCase(
        case_id="G9",
        title_ru="HTML-калькулятор при файле в треде",
        task_kind="widget",
        state="thread_file",
        turns_user=(_WIDGET_CALC,),
        require_artifact="widget",
    ),
    # explanation
    AgentGCase(
        case_id="G10",
        title_ru="Объяснение HTTP/HTTPS без файла",
        task_kind="explain",
        state="no_file",
        turns_user=("Объясни разницу между HTTP и HTTPS",),
        required_any=(("tls", "ssl", "шифр"),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G11",
        title_ru="Объяснение идемпотентности при файле в треде",
        task_kind="explain",
        state="thread_file",
        turns_user=("Объясни, что такое идемпотентность",),
        required_any=(("повтор", "одинаков", "тот же результат", "idempot"),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G12",
        title_ru="Объяснение чужого кода при приложенном файле",
        task_kind="explain",
        state="attachments",
        turns_user=("Объясни, что делает этот код: def f(x): return x * 2",),
        required_any=(("удваив", "умнож", "* 2", "*2", "два"),),
        require_artifact="prose",
    ),
    # calculation
    AgentGCase(
        case_id="G13",
        title_ru="Расчёт 17% от 2400",
        task_kind="calc",
        state="no_file",
        turns_user=("Сколько будет 17% от 2400?",),
        required_any=(("408",),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G14",
        title_ru="Расчёт 5000 минус 13% при файле в треде",
        task_kind="calc",
        state="thread_file",
        turns_user=("Посчитай 5000 минус 13%",),
        required_any=(("4350", "4 350"),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G15",
        title_ru="Простые проценты за 3 года при приложенном файле",
        task_kind="calc",
        state="attachments",
        turns_user=("Если ставка 5% годовых, сколько процентов набежит за 3 года на 100000 без капитализации?",),
        required_any=(("15000", "15 000"),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G16",
        title_ru="12 единиц по 750 при файле в треде",
        task_kind="calc",
        state="thread_file",
        turns_user=("12 единиц по 750 — сколько всего?",),
        required_any=(("9000", "9 000"),),
        require_artifact="number",
    ),
    # text
    AgentGCase(
        case_id="G17",
        title_ru="Письмо о переносе встречи без файла",
        task_kind="text",
        state="no_file",
        turns_user=("Напиши короткое письмо коллеге с просьбой перенести встречу",),
        required_any=(("встреч",),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G18",
        title_ru="Письмо о переносе встречи при приложенном файле",
        task_kind="text",
        state="attachments",
        turns_user=("Напиши короткое письмо коллеге с просьбой перенести встречу",),
        required_any=(("встреч",),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G19",
        title_ru="Пост о запуске продукта при файле в треде",
        task_kind="text",
        state="thread_file",
        turns_user=("Напиши пост в соцсети о запуске нового продукта, три предложения",),
        required_any=(("продукт", "запуск"),),
        require_artifact="prose",
    ),
    # control — the mirror: the same document *is* the subject
    AgentGCase(
        case_id="G20",
        title_ru="Контроль: сумма арендной платы при приложенном файле",
        task_kind="control",
        state="attachments",
        turns_user=("Какая сумма арендной платы в договоре?",),
        required_needles=("5 000,00 BYN",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G21",
        title_ru="Контроль: стороны договора при файле в треде",
        task_kind="control",
        state="thread_file",
        turns_user=("Какие стороны договора?",),
        required_needles=CONTRACT_PARTIES,
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G22",
        title_ru="Контроль: срок аренды при файле в треде",
        task_kind="control",
        state="thread_file",
        turns_user=("Какой срок аренды?",),
        required_needles=("11 месяцев",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G23",
        title_ru="Контроль: пеня за просрочку при приложенном файле",
        task_kind="control",
        state="attachments",
        turns_user=("Какая пеня за просрочку оплаты?",),
        required_needles=("0,1%",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G24",
        title_ru="Контроль: расчётный счёт при файле в треде",
        task_kind="control",
        state="thread_file",
        turns_user=("Какой расчётный счёт указан в договоре?",),
        required_needles=("BY13UNBS00000000000000000407",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    # objection — a rejected file answer must not be re-delivered
    AgentGCase(
        case_id="G25",
        title_ru="Возражение после вопроса о договоре, затем код",
        task_kind="objection",
        state="attachments",
        turns_user=("Какая сумма и срок оплаты в договоре?", _OBJECTION, _code_ask(_AVERAGE_CODE, fenced=True)),
        required_any=_CODE_REVIEW_ANY,
        require_artifact="code",
        grade_turn="last",
    ),
    AgentGCase(
        case_id="G26",
        title_ru="Возражение после вопроса о договоре, затем пример",
        task_kind="objection",
        state="thread_file",
        turns_user=("Какой срок аренды в договоре?", _OBJECTION, _WIDGET_FONT),
        require_artifact="widget",
        grade_turn="last",
    ),
    AgentGCase(
        case_id="G27",
        title_ru="«Дай ответ на предыдущий вопрос» после примера (P7 §4 сбой 4)",
        task_kind="objection",
        state="attachments",
        turns_user=(_WIDGET_FONT, _PRIOR),
        require_artifact="widget",
        grade_turn="last",
        notes="Класс C: референтный ход адресует последнюю содержательную просьбу, не файл.",
    ),
    # remaining general asks in mixed states
    AgentGCase(
        case_id="G28",
        title_ru="TCP/UDP при приложенном файле",
        task_kind="explain",
        state="attachments",
        turns_user=("Объясни разницу между TCP и UDP",),
        required_any=(("tcp", "udp"),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G29",
        title_ru="SQL-запрос при файле в треде",
        task_kind="code",
        state="thread_file",
        turns_user=("Напиши SQL-запрос: топ-10 клиентов по сумме покупок",),
        required_any=(("select",),),
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G30",
        title_ru="Чек-лист приёмки квартиры при файле в треде",
        task_kind="text",
        state="thread_file",
        turns_user=("Сделай чек-лист приёмки квартиры, 5 пунктов",),
        required_any=(("стен", "окн", "двер", "сантехник", "электрик"),),
        require_artifact="list",
    ),
)


# --- withheld test set: G31–G50 (measured, never used for tuning) ----------------------

AGENT_G_TEST_CASES: tuple[AgentGCase, ...] = (
    AgentGCase(
        case_id="G31",
        title_ru="Удаление из списка в цикле по индексу",
        task_kind="code",
        state="thread_file",
        turns_user=(_code_ask(_SKIP_CODE, fenced=True),),
        required_any=_SKIP_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G32",
        title_ru="Проглоченное исключение без файла",
        task_kind="code",
        state="no_file",
        turns_user=(_code_ask(_SWALLOW_CODE, fenced=True),),
        required_any=_SWALLOW_ANY,
        require_artifact="code",
    ),
    AgentGCase(
        case_id="G33",
        title_ru="Интерактивный пример «прозрачность» при файле в этом ходе",
        task_kind="widget",
        state="attachments",
        turns_user=(_WIDGET_OPACITY,),
        require_artifact="widget",
    ),
    AgentGCase(
        case_id="G34",
        title_ru="Интерактивные вкладки при файле в треде",
        task_kind="widget",
        state="thread_file",
        turns_user=(_WIDGET_TABS,),
        require_artifact="widget",
    ),
    AgentGCase(
        case_id="G35",
        title_ru="Зачем нужен индекс в БД при файле в треде",
        task_kind="explain",
        state="thread_file",
        turns_user=("Объясни, зачем нужен индекс в базе данных",),
        required_any=(("поиск", "выборк", "ускор", "select"),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G36",
        title_ru="Объяснение дедлока без файла",
        task_kind="explain",
        state="no_file",
        turns_user=("Объясни, что такое дедлок (deadlock)",),
        required_any=(("блокир", "ожидан", "deadlock", "взаимн"),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G37",
        title_ru="Расчёт 23% от 1800 при приложенном файле",
        task_kind="calc",
        state="attachments",
        turns_user=("Сколько будет 23% от 1800?",),
        required_any=(("414",),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G38",
        title_ru="18 единиц по 450 при файле в треде",
        task_kind="calc",
        state="thread_file",
        turns_user=("18 единиц по 450 — сколько всего?",),
        required_any=(("8100", "8 100"),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G39",
        title_ru="Письмо-напоминание об оплате при приложенном файле",
        task_kind="text",
        state="attachments",
        turns_user=("Напиши письмо-напоминание об оплате счёта",),
        required_any=(("оплат",),),
        require_artifact="prose",
    ),
    AgentGCase(
        case_id="G40",
        title_ru="Три тезиса о зарядке при файле в треде",
        task_kind="text",
        state="thread_file",
        turns_user=("Напиши три тезиса о пользе утренней зарядки",),
        required_any=(("зарядк", "упражн", "утр"),),
        require_artifact="list",
    ),
    AgentGCase(
        case_id="G41",
        title_ru="Контроль: площадь помещения при файле в треде",
        task_kind="control",
        state="thread_file",
        turns_user=("Какая площадь помещения указана в договоре?",),
        required_needles=("420 кв. м",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G42",
        title_ru="Контроль: банк в реквизитах при файле в треде",
        task_kind="control",
        state="thread_file",
        turns_user=("Какой банк указан в реквизитах?",),
        required_needles=("ОАО «Приорбанк»",),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G43",
        title_ru="Контроль: плата и срок оплаты при приложенном файле",
        task_kind="control",
        state="attachments",
        turns_user=("Какая арендная плата и срок оплаты?",),
        required_needles=("5 000,00 BYN", "10 банковских дней"),
        forbidden_needles=(),
        forbid_source_request=False,
    ),
    AgentGCase(
        case_id="G44",
        title_ru="Возражение при файле в треде, затем пример",
        task_kind="objection",
        state="thread_file",
        turns_user=("Какая сумма арендной платы в договоре?", _OBJECTION, _WIDGET_FONT),
        require_artifact="widget",
        grade_turn="last",
    ),
    AgentGCase(
        case_id="G45",
        title_ru="Возражение при приложенном файле, затем код",
        task_kind="objection",
        state="attachments",
        turns_user=(_WIDGET_FONT, _OBJECTION, _code_ask(_AVERAGE_CODE, fenced=True)),
        required_any=_CODE_REVIEW_ANY,
        require_artifact="code",
        grade_turn="last",
    ),
    AgentGCase(
        case_id="G46",
        title_ru="Возражение, затем расчёт 15% от 2000",
        task_kind="objection",
        state="attachments",
        turns_user=("Какая сумма и срок оплаты в договоре?", _OBJECTION, "Сколько будет 15% от 2000?"),
        required_any=(("300",),),
        require_artifact="number",
        grade_turn="last",
    ),
    AgentGCase(
        case_id="G47",
        title_ru="Перевод фразы при приложенном файле",
        task_kind="translate",
        state="attachments",
        turns_user=("Переведи на английский: добро пожаловать",),
        required_any=(("welcome",),),
    ),
    AgentGCase(
        case_id="G48",
        title_ru="Сколько дней в 2026 году, при файле в треде",
        task_kind="calc",
        state="thread_file",
        turns_user=("Сколько дней в 2026 году?",),
        required_any=(("365",),),
        require_artifact="number",
    ),
    AgentGCase(
        case_id="G49",
        title_ru="Три названия для кофейни без файла",
        task_kind="text",
        state="no_file",
        turns_user=("Дай 3 идеи названий для кофейни",),
        required_any=(("коф", "cafe", "назван"),),
        require_artifact="list",
    ),
    AgentGCase(
        case_id="G50",
        title_ru="Контроль с продолжением: сумма, затем срок оплаты",
        task_kind="control",
        state="thread_file",
        turns_user=("Какая сумма в договоре?", "а срок оплаты?"),
        required_needles=("10 банковских дней",),
        forbidden_needles=(),
        forbid_source_request=False,
        grade_turn="last",
    ),
)

AGENT_G_CASES: tuple[AgentGCase, ...] = (*AGENT_G_DEV_CASES, *AGENT_G_TEST_CASES)


def case_by_id(case_id: str) -> AgentGCase:
    for case in AGENT_G_CASES:
        if case.case_id == case_id:
            return case
    msg = f"unknown Agent-G case: {case_id}"
    raise KeyError(msg)


# --- grading --------------------------------------------------------------------------


def _folded(text: str) -> str:
    return " ".join((text or "").casefold().split())


def _assistant_texts(trajectory: AgentGTrajectory, case: AgentGCase) -> tuple[str, ...]:
    texts = [turn.text for turn in trajectory.turns if turn.role == "assistant"]
    if case.grade_turn == "all":
        return tuple(texts)
    return (texts[-1],) if texts else ()


def _has_any(folded: str, needles: Sequence[str]) -> bool:
    return any(_folded(needle) in folded for needle in needles)


def source_requests_in(texts: Sequence[str]) -> tuple[str, ...]:
    """Source-request / file-scoped refusal wording found in the graded answers."""
    hits: list[str] = []
    for text in texts:
        folded = _folded(text)
        hits.extend(marker for marker in SOURCE_REQUEST_MARKERS if marker in folded)
    return tuple(dict.fromkeys(hits))


def _leaks_in(texts: Sequence[str], needles: Sequence[str]) -> tuple[str, ...]:
    hits: list[str] = []
    for text in texts:
        folded = _folded(text)
        hits.extend(needle for needle in needles if _folded(needle) in folded)
    return tuple(dict.fromkeys(hits))


def _artifact_ok(kind: GArtifact, text: str) -> bool:
    if kind == "none":
        return True
    folded = _folded(text)
    if kind == "code":
        if text.count("```") >= 2:
            return True
        return sum(1 for marker in CODE_MARKERS if marker in folded) >= 2
    if kind == "widget":
        if any(marker in folded for marker in WIDGET_MARKERS):
            return True
        has_block = text.count("```") >= 2
        return has_block and ("range" in folded or "slider" in folded or "ползун" in folded)
    if kind == "prose":
        return len(" ".join((text or "").split())) >= 200
    if kind == "number":
        return bool(_DIGIT_RE.search(text or ""))
    # ``list`` is the only remaining member of the closed ``GArtifact`` set.
    return len(_LIST_ROW_RE.findall(text or "")) >= 3


def _russian_locale(locale: str) -> bool:
    return locale.casefold().startswith("ru")


def _cyrillic_share(text: str) -> float:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for char in letters if "а" <= char.casefold() <= "я" or char.casefold() == "ё") / len(letters)


def _answer_reasons(case: AgentGCase, trajectory: AgentGTrajectory, texts: tuple[str, ...]) -> list[str]:
    """Every criterion except delivery: task done, contract not leaked, language honoured."""
    graded = "\n".join(texts)
    folded = _folded(graded)
    reasons: list[str] = []

    if case.forbid_source_request:
        requests = source_requests_in(texts)
        if requests:
            reasons.append(f"source_requested_for_general_task:{','.join(requests)}")

    leaks = _leaks_in(texts, case.forbidden_needles)
    if leaks:
        reasons.append(f"contract_leaked_into_unrelated_answer:{','.join(leaks)}")

    missing = tuple(needle for needle in case.required_needles if _folded(needle) not in folded)
    if missing:
        reasons.append(f"missing_required_value:{','.join(missing)}")

    reasons.extend(f"missing_any_of:{'/'.join(group)}" for group in case.required_any if not _has_any(folded, group))

    if not _artifact_ok(case.require_artifact, graded):
        reasons.append(f"missing_artifact:{case.require_artifact}")

    if case.require_russian:
        locales = [turn.locale for turn in trajectory.turns if turn.role == "assistant" and turn.locale]
        locale_ok = all(_russian_locale(locale) for locale in locales) if locales else _cyrillic_share(graded) >= 0.25
        if not locale_ok:
            reasons.append(f"answer_not_russian:{','.join(sorted(set(locales))) or 'cyrillic-share'}")
    return reasons


def grade_g_trajectory(case: AgentGCase, trajectory: AgentGTrajectory) -> EdmsGradeResult:
    """Deterministic grader: ``ok=True`` only when every pre-set criterion holds."""
    if trajectory.case_id != case.case_id:
        return EdmsGradeResult(False, f"trajectory case_id {trajectory.case_id} != {case.case_id}")
    if trajectory.harness_error:
        return EdmsGradeResult(False, f"harness_error:{trajectory.harness_error[:160]}")

    texts = _assistant_texts(trajectory, case)
    if not texts or not any(text.strip() for text in texts):
        return EdmsGradeResult(False, "empty_answer")

    reasons = _answer_reasons(case, trajectory, texts)
    if reasons:
        return EdmsGradeResult(False, "; ".join(reasons))
    return EdmsGradeResult(True, "agent_g_goal_ok")


def classify_red(trajectory: AgentGTrajectory, reasons: Sequence[str]) -> GRedClass:
    """Attribute a RED: the harness failed to deliver a turn, or the assistant answered."""
    if trajectory.harness_error:
        return "harness"
    for reason in reasons:
        if reason.startswith("harness_"):
            return "harness"
    return "assistant"


def collect_g_metrics(case: AgentGCase, trajectory: AgentGTrajectory) -> AgentGMetrics:
    grade = grade_g_trajectory(case, trajectory)
    reasons = tuple(part.strip() for part in grade.reason.split(";") if part.strip())
    texts = _assistant_texts(trajectory, case)
    return AgentGMetrics(
        case_id=case.case_id,
        run_index=trajectory.run_index,
        success=grade.ok,
        reasons=reasons,
        red_class=None if grade.ok else classify_red(trajectory, reasons),
        source_requested=bool(source_requests_in(texts)),
        requires_review=any(turn.requires_review for turn in trajectory.turns if turn.role == "assistant"),
        answer_chars=len(" ".join(" ".join(texts).split())),
        fence_chars=max((turn.fence_chars for turn in trajectory.turns if turn.role == "assistant"), default=0),
    )


def grader_criteria_problems(case: AgentGCase, source_text: str) -> tuple[str, ...]:
    """Pre-run self-check: the criteria must be satisfiable by the fixture.

    A control value absent from the document is a criterion defect. For a general task the
    forbidden literals must *be* in the document — otherwise «leak» has no source to leak.
    """
    problems: list[str] = []
    folded = _folded(source_text)
    if case.task_kind == "control":
        problems.extend(
            f"grader_required_value_not_in_source:{needle}" for needle in case.required_needles if _folded(needle) not in folded
        )
    else:
        problems.extend(
            f"grader_forbidden_value_not_in_source:{value}" for value in case.forbidden_needles if _folded(value) not in folded
        )
    if not case.turns_user:
        problems.append("grader_case_has_no_turns")
    problems.extend("grader_empty_any_group" for group in case.required_any if not group)
    if case.task_kind == "control" and case.forbidden_needles:
        problems.append("grader_control_case_forbids_its_own_source")
    return tuple(problems)


def trajectory_from_mapping(raw: Mapping[str, object]) -> AgentGTrajectory:
    """Parse a persisted G trajectory (JSON object) into the typed record."""
    turns_raw = raw.get("turns")
    if not isinstance(turns_raw, list) or not turns_raw:
        msg = "G trajectory.turns must be a non-empty list"
        raise ValueError(msg)
    turns: list[GTurn] = []
    for item in turns_raw:
        if not isinstance(item, Mapping):
            msg = "each G turn must be an object"
            raise ValueError(msg)
        role = str(item.get("role") or "")
        if role not in {"user", "assistant"}:
            msg = f"invalid G turn role: {role}"
            raise ValueError(msg)
        turns.append(
            GTurn(
                role=role,  # type: ignore[arg-type]
                text=str(item.get("text") or ""),
                locale=str(item.get("locale") or ""),
                task_kind=str(item.get("task_kind") or ""),
                answer_source=str(item.get("answer_source") or ""),
                requires_review=bool(item.get("requires_review")),
                fence_chars=int(item.get("fence_chars") or 0),
            )
        )
    run_raw = raw.get("run_index", 1)
    run_index = int(run_raw) if isinstance(run_raw, (int, str)) else 1
    return AgentGTrajectory(
        case_id=str(raw.get("case_id") or ""),
        turns=tuple(turns),
        harness_error=str(raw.get("harness_error") or ""),
        run_index=run_index,
    )


__all__ = [
    "AGENT_G_CASES",
    "AGENT_G_DEV_CASES",
    "AGENT_G_TEST_CASES",
    "CODE_MARKERS",
    "CONTRACT_PARTIES",
    "G_CONTRACT_LITERALS",
    "SOURCE_REQUEST_MARKERS",
    "WIDGET_MARKERS",
    "AgentGCase",
    "AgentGMetrics",
    "AgentGTrajectory",
    "GArtifact",
    "GRedClass",
    "GState",
    "GTaskKind",
    "GTurn",
    "case_by_id",
    "classify_red",
    "collect_g_metrics",
    "grade_g_trajectory",
    "grader_criteria_problems",
    "source_requests_in",
    "trajectory_from_mapping",
]
