import logging
import os
import re
import sqlite3
import json
import asyncio
from io import BytesIO
from pathlib import Path
from datetime import datetime, timezone
from html import escape
from typing import Final

import httpx
from dotenv import load_dotenv
from telegram import ReplyKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters


load_dotenv()

TOKEN: Final[str | None] = os.getenv("BOT_TOKEN")
AI_API_KEY: Final[str | None] = os.getenv("AI_API_KEY")
AI_BASE_URL: Final[str] = os.getenv("AI_BASE_URL", "https://openrouter.ai/api/v1")
AI_MODEL: Final[str] = os.getenv("AI_MODEL", "gpt-4o-mini")
USE_LOCAL_AI: Final[bool] = os.getenv("USE_LOCAL_AI", "1").strip().lower() in {
    "1",
    "true",
    "yes",
}
ADMIN_CHAT_ID_RAW: Final[str | None] = os.getenv("ADMIN_CHAT_ID")
DEPUTY_CHAT_ID_RAW: Final[str | None] = os.getenv("DEPUTY_CHAT_ID")
TEACHERS_CHAT_ID_RAW: Final[str | None] = os.getenv("TEACHERS_CHAT_ID")
MANAGEMENT_CHAT_ID_RAW: Final[str | None] = os.getenv("MANAGEMENT_CHAT_ID")
ENABLE_WEB_SEARCH: Final[bool] = os.getenv("ENABLE_WEB_SEARCH", "1").strip().lower() in {
    "1",
    "true",
    "yes",
}
WEB_ALWAYS_ON: Final[bool] = os.getenv("WEB_ALWAYS_ON", "1").strip().lower() in {
    "1",
    "true",
    "yes",
}
DB_PATH: Final[str] = os.getenv("DB_PATH", "students_messages.db")
VOCAB_PATH: Final[str] = os.getenv("VOCAB_PATH", "local_ai_vocabulary.json")
MAX_HISTORY_MESSAGES: Final[int] = int(os.getenv("MAX_HISTORY_MESSAGES", "14"))
AI_REQUEST_RETRIES: Final[int] = int(os.getenv("AI_REQUEST_RETRIES", "2"))
AI_HTTP_TIMEOUT_SECONDS: Final[int] = int(os.getenv("AI_HTTP_TIMEOUT_SECONDS", "45"))
AUTO_PLAN_ENABLED: Final[bool] = os.getenv("AUTO_PLAN_ENABLED", "1").strip().lower() in {
    "1",
    "true",
    "yes",
}
SHORT_INPUT_WORDS_LIMIT: Final[int] = int(os.getenv("SHORT_INPUT_WORDS_LIMIT", "3"))

ADMIN_CHAT_ID: int | None = int(ADMIN_CHAT_ID_RAW) if ADMIN_CHAT_ID_RAW else None
DEPUTY_CHAT_ID: int | None = int(DEPUTY_CHAT_ID_RAW) if DEPUTY_CHAT_ID_RAW else None
TEACHERS_CHAT_ID: int | None = int(TEACHERS_CHAT_ID_RAW) if TEACHERS_CHAT_ID_RAW else None
MANAGEMENT_CHAT_ID: int | None = int(MANAGEMENT_CHAT_ID_RAW) if MANAGEMENT_CHAT_ID_RAW else None

BTN_ASK_AI: Final[str] = "🤖 AI-дан сұрақ қою"
BTN_SUPPORT: Final[str] = "🆘 Көмек сұрау"
BTN_PROFILE: Final[str] = "👤 Менің профилім"
BTN_STUDY: Final[str] = "📚 Оқу және бағалар"
BTN_SAFETY: Final[str] = "🛡 Буллинг/қауіп туралы"
BTN_WEB: Final[str] = "🌐 Интернеттен ақпарат"
SUPPORT_ESCALATION_TEXT: Final[str] = (
    "Маңызды: егер буллинг, кибербуллинг немесе психологиялық қысым болса, "
    "директорға, мектеп психологына немесе тәрбие ісі жөніндегі директордың "
    "орынбасарына дереу хабарлау қажет."
)

logging.basicConfig(
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def load_vocab() -> dict[str, list[str]]:
    default_vocab: dict[str, list[str]] = {
        "risk": [
            "буллинг",
            "кибербуллинг",
            "қорқыту",
            "мазақ",
            "қысым",
            "жәбір",
            "травля",
            "насилие",
            "зорлық",
            "зомбылық",
            "bullying",
            "cyberbullying",
            "violence",
            "суицид",
            "suicide",
            "депрессия",
            "өмірден кет",
            "озимди олтир",
            "өзімді өлтір",
            "өзіме қол жұмса",
            "покончить с собой",
            "умереть",
            "не хочу жить",
            "хочу умереть",
        ],
        "serious": [
            "суицид",
            "suicide",
            "өлтір",
            "зорлық",
            "насилие",
            "полиция",
            "қауіп",
            "угроза",
            "өмірден кет",
            "покончить",
            "умереть",
            "cut myself",
            "hurt myself",
        ],
        "bullying": ["буллинг", "кибербуллинг", "травля", "қорқыту", "мазақ", "қысым"],
        "grades": [
            "баға",
            "оценка",
            "журнал",
            "күнделік",
            "емтихан",
            "экзамен",
            "сабақ",
            "мұғалім",
            "учитель",
        ],
        "web_triggers": [
            "кто",
            "что",
            "когда",
            "где",
            "новост",
            "факт",
            "интернет",
            "сайт",
            "статистика",
            "қандай",
            "қашан",
            "қайда",
        ],
    }

    vocab_file = Path(VOCAB_PATH)
    if not vocab_file.exists():
        return default_vocab

    try:
        loaded = json.loads(vocab_file.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to load vocabulary file: %s", exc)
        return default_vocab

    merged = default_vocab.copy()
    for key, values in loaded.items():
        if not isinstance(values, list):
            continue
        normalized_values = [str(v).strip().lower() for v in values if str(v).strip()]
        if key in merged:
            merged[key] = list(dict.fromkeys(merged[key] + normalized_values))
        else:
            merged[key] = list(dict.fromkeys(normalized_values))
    return merged


VOCAB: Final[dict[str, list[str]]] = load_vocab()


def vocab_terms(group: str) -> list[str]:
    return VOCAB.get(group, [])


def contains_any(text: str, terms: list[str]) -> bool:
    return any(term in text for term in terms)


def is_follow_up_question(question: str, previous_student_text: str) -> bool:
    current = normalize_text(question)
    previous = normalize_text(previous_student_text)
    if not previous:
        return False

    short_follow_ups = {
        "иә",
        "жоқ",
        "да",
        "жарайды",
        "ок",
        "okay",
        "тағы",
        "тағы да",
        "түсінбедім",
        "қайта",
        "жалғастыр",
        "продолжай",
        "ещё",
    }
    if current in short_follow_ups:
        return True

    if len(current.split()) <= 3 and any(
        marker in current for marker in ("тағы", "ещё", "толығырақ", "подробнее", "қайта")
    ):
        return True

    return bool(previous) and any(
        marker in current for marker in ("осы", "бұл", "мына", "этот", "это")
    )


def is_support_risk_text(text: str) -> bool:
    lowered = normalize_text(text)
    return contains_any(lowered, vocab_terms("risk"))


def detect_risk_reason(text: str) -> str:
    lowered = normalize_text(text)
    reason_map = {
        "буллинг": "Буллинг белгілері анықталды",
        "кибербуллинг": "Кибербуллинг белгілері анықталды",
        "травля": "Травля/қысым туралы хабарлама анықталды",
        "қорқыту": "Қорқыту/қоқан-лоқы белгісі анықталды",
        "насилие": "Зорлық-зомбылық қаупі туралы хабарлама",
        "зорлық": "Зорлық-зомбылық қаупі туралы хабарлама",
        "суицид": "Өзіне зиян келтіру қаупі байқалды",
        "өмірден кет": "Өмірден кету/өзіне зиян келтіру қаупі байқалды",
        "өзіме қол жұмса": "Өзіне зиян келтіру қаупі байқалды",
        "умереть": "Өзіне зиян келтіру қаупі байқалды",
        "депресс": "Психологиялық дағдарыс белгілері байқалды",
    }
    for keyword, reason in reason_map.items():
        if keyword in lowered:
            return reason
    return "Қауіп санатындағы (буллинг/насилие) хабарлама анықталды"


def detect_topic(text: str) -> str:
    lowered = normalize_text(text)
    if is_support_risk_text(lowered):
        return "serious"

    if contains_any(lowered, vocab_terms("serious")):
        return "serious"
    if contains_any(lowered, vocab_terms("bullying")):
        return "bullying"
    if contains_any(lowered, vocab_terms("grades")):
        return "grades"
    return "general"


def route_group_chat_id(topic: str) -> tuple[int | None, str]:
    if topic == "serious":
        return MANAGEMENT_CHAT_ID, "Серьезный случай (директор + завучи)"
    if topic == "bullying":
        return DEPUTY_CHAT_ID, "Буллинг/травля (группа завучей)"
    if topic == "grades":
        return TEACHERS_CHAT_ID, "Оценки/учеба (группа учителей)"
    return ADMIN_CHAT_ID, "Общая категория (админ-чат)"


def needs_web_search(question: str) -> bool:
    if not ENABLE_WEB_SEARCH:
        return False
    text = normalize_text(question)
    if WEB_ALWAYS_ON:
        return True
    return "?" in question or contains_any(text, vocab_terms("web_triggers"))


async def fetch_web_context(question: str) -> str:
    query = question.strip()
    if not query:
        return ""
    for attempt in range(AI_REQUEST_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(
                    "https://api.duckduckgo.com/",
                    params={
                        "q": query,
                        "format": "json",
                        "no_html": "1",
                        "no_redirect": "1",
                    },
                )
            response.raise_for_status()
            data = response.json()
            abstract = (data.get("AbstractText") or "").strip()
            heading = (data.get("Heading") or "").strip()
            related = data.get("RelatedTopics") or []
            related_text = ""
            if related:
                first = related[0]
                if isinstance(first, dict):
                    related_text = (first.get("Text") or "").strip()
            answer = (data.get("Answer") or "").strip()
            snippets = [item for item in [heading, abstract, answer, related_text] if item]
            if not snippets:
                # Fallback: light Wikipedia summary.
                async with httpx.AsyncClient(timeout=20) as client:
                    wiki_resp = await client.get(
                        "https://en.wikipedia.org/api/rest_v1/page/summary/" + query.replace(" ", "_")
                    )
                if wiki_resp.status_code == 200:
                    wiki_data = wiki_resp.json()
                    wiki_extract = (wiki_data.get("extract") or "").strip()
                    if wiki_extract:
                        return wiki_extract[:700]
                return ""
            return " | ".join(snippets)[:700]
        except Exception as exc:
            if attempt >= AI_REQUEST_RETRIES:
                logger.warning("Web search failed: %s", exc)
                return ""
            await asyncio.sleep(0.5 * (attempt + 1))
    return ""


def recommend_contact(question: str) -> tuple[str, str]:
    text = normalize_text(question)

    bullying_keywords = [
        "буллинг",
        "кибербуллинг",
        "мазақ",
        "қорқыту",
        "травля",
        "қысым",
    ]
    emotional_keywords = [
        "уайым",
        "стресс",
        "депресс",
        "жалғыз",
        "қорқ",
        "жылай",
        "суицид",
    ]
    academic_keywords = [
        "матем",
        "физик",
        "химия",
        "биология",
        "тарих",
        "ағылшын",
        "қазақ тілі",
        "есеп",
        "формула",
        "сабақ",
        "баға",
        "емтихан",
    ]
    behavior_keywords = ["тәртіп", "кешігу", "жанжал", "ұрыс", "конфликт"]

    if any(keyword in text for keyword in bullying_keywords):
        return (
            "Мектеп психологы немесе директордың тәрбие ісі жөніндегі орынбасары",
            "Буллинг/кибербуллинг жағдайында бұл мамандар қауіпсіздік пен қорғау шарасын тез іске қосады.",
        )
    if any(keyword in text for keyword in emotional_keywords):
        return (
            "Мектеп психологы",
            "Эмоциялық ауыр жағдайда бірінші кәсіби қолдауды психолог береді.",
        )
    if any(keyword in text for keyword in behavior_keywords):
        return (
            "Сынып жетекшісі және директордың тәрбие ісі жөніндегі орынбасары",
            "Тәртіп және сыныптағы қатынас мәселесін осы кісілер жүйелі түрде шешеді.",
        )
    if any(keyword in text for keyword in academic_keywords):
        return (
            "Пән мұғалімі немесе сынып жетекшісі",
            "Оқу үлгерімі, түсінбеген тақырып және бағалау бойынша ең дұрыс бағытты мұғалім береді.",
        )
    return (
        "Сынып жетекшісі",
        "Жағдай анық емес кезде сынып жетекшісі мәселені тиісті маманға дұрыс бағыттайды.",
    )


def detect_intent(question: str) -> str:
    text = normalize_text(question)
    intent_keywords = {
        "safety": list(
            dict.fromkeys(
                vocab_terms("risk")
                + vocab_terms("serious")
                + vocab_terms("bullying")
                + ["буллинг", "кибербуллинг", "травля", "қорқыту", "насилие", "зорлық", "суицид"]
            )
        ),
        "emotional": list(
            dict.fromkeys(
                vocab_terms("emotional") + ["уайым", "депресс", "жалғыз", "жылай", "стресс", "қинал"]
            )
        ),
        "study": list(
            dict.fromkeys(
                vocab_terms("grades")
                + vocab_terms("study")
                + [
                    "матем",
                    "алгебра",
                    "геометр",
                    "физик",
                    "химия",
                    "биология",
                    "тарих",
                    "есеп",
                    "формула",
                    "теңдеу",
                    "емтихан",
                    "сабақ",
                ]
            )
        ),
        "communication": ["қалай айту", "қалай сөйлесу", "көмек сұрау", "хат жазу"],
    }
    for intent, keywords in intent_keywords.items():
        if any(keyword in text for keyword in keywords):
            return intent
    return "general"


def detect_urgency(question: str) -> str:
    text = normalize_text(question)
    high_risk_keywords = ["қазір", "шұғыл", "қорқып тұрмын", "ұрып", "өлтір", "суицид"]
    if any(keyword in text for keyword in high_risk_keywords) or is_support_risk_text(text):
        return "high"
    medium_keywords = ["уайым", "жанжал", "қысым", "қиын", "нашар"]
    if any(keyword in text for keyword in medium_keywords):
        return "medium"
    return "normal"


def build_contact_block(question: str) -> str:
    who_to_contact, contact_reason = recommend_contact(question)
    return f"👤 Кімге жүгіну керек: {who_to_contact}\nНеге: {contact_reason}"


def build_quality_footer(intent: str) -> str:
    if intent == "study":
        return "📌 Қаласаң, осыны нақты тапсырмаң бойынша 3-5 қадамдық шешімге айналдырып беремін."
    if intent in {"safety", "emotional"}:
        return "📌 Қаласаң, мен сен үшін мұғалімге/психологқа жіберетін қысқа дайын мәтін құрып беремін."
    return "📌 Қажет болса, сұрағыңды нақтылап жібер — одан да дәл жауап беремін."


def build_micro_plan(intent: str) -> str:
    if intent == "study":
        return (
            "🧠 Қысқа жоспар:\n"
            "1) Тақырыпты 1-2 ережеге қысқартамын\n"
            "2) Есепті қадамдап шығару жолын беремін\n"
            "3) Соңында өзің тексеретін mini-checklist қосамын"
        )
    if intent in {"safety", "emotional"}:
        return (
            "🧠 Қысқа жоспар:\n"
            "1) Қауіп деңгейін тез бағалаймыз\n"
            "2) Қазір жасайтын 2-3 қауіпсіз қадамды беремін\n"
            "3) Кімге және қалай хабарласу мәтінін дайындаймын"
        )
    return (
        "🧠 Қысқа жоспар:\n"
        "1) Мәселені нақтылаймыз\n"
        "2) Бірден қолданатын әрекет ұсынамын\n"
        "3) Нәтижені қалай тексеруді көрсетемін"
    )


def build_autonomous_clarifier(question: str, intent: str) -> str:
    text = normalize_text(question)
    if intent == "study":
        has_topic = any(k in text for k in ["матем", "физик", "химия", "биология", "тарих", "есеп"])
        has_grade = any(marker in text for marker in ["сынып", "класс", "7-", "8-", "9-", "10-", "11-"])
        if not has_topic:
            return "Алдымен пән мен тақырыпты жазшы (мысалы: алгебра, квадрат теңдеу)."
        if not has_grade:
            return "Қай сынып екенін жазшы, сонда түсіндіру деңгейін дәл қоямын."
        return "Есептің нақты шартын жібер, мен бірден қадамдап шығарып беремін."
    if intent in {"safety", "emotional"}:
        if any(k in text for k in ["қазір", "шұғыл", "қорқ", "суицид", "өлтір"]):
            return "Қазір жаныңда сенімді ересек адам бар ма? Бар болса, бірден соған айт."
        return "Бұл жағдай қашан және қай жерде жиі болады? 1-2 сөйлем жеткілікті."
    return "Нақты нәтижені 1 сөйлеммен жазшы: дәл неге қол жеткізгің келеді?"


def build_short_input_response(question: str, intent: str) -> str:
    text = normalize_text(question)
    if not text:
        return "Хабарлама бос сияқты. 1 қысқа сөйлем жазшы, мен бірден көмектесемін."
    if intent == "study":
        return (
            "Қабылдадым. Аз сөзбен де көмектесемін.\n"
            "Пән + тақырыпты 2-3 сөзбен жаз (мысалы: «алгебра квадрат теңдеу»), "
            "сосын мен қадамдап түсіндіремін."
        )
    if intent in {"safety", "emotional"}:
        return (
            "Сені түсіндім. Қысқа жазсаң да жарайды.\n"
            "Қазір қауіп бар ма? «иә/жоқ» деп жаз. Сосын мен нақты қауіпсіздік қадамдарын беремін."
        )
    return (
        "Түсіндім. Өте қысқа хабарлама болса да жауап беремін.\n"
        "Мақсатыңды 2-4 сөзбен жаз: мысалы «есеп шығару», «кеңес керек», «интернеттен тап»."
    )


def local_ai_response(question: str, history: list[tuple[str, str]]) -> str:
    text = normalize_text(question)
    previous_student_messages = [msg for role, msg in history if role == "student"]
    previous_student_text = (
        normalize_text(previous_student_messages[-1]) if previous_student_messages else ""
    )
    intent = detect_intent(question)
    urgency = detect_urgency(question)

    greeting_words = ["сәлем", "сәлем", "привет", "hello", "hi"]
    thanks_words = ["рахмет", "thank", "спасибо", "көп рақмет"]
    study_words = [
        "матем",
        "алгебра",
        "геометр",
        "физик",
        "химия",
        "биология",
        "тарих",
        "ағылшын",
        "қазақ тілі",
        "информат",
        "есеп",
        "формула",
        "теңдеу",
    ]
    emotional_words = [
        "қорқ",
        "уайым",
        "стресс",
        "жылай",
        "жалғыз",
        "депресс",
        "шарша",
        "қинал",
    ]
    conflict_words = [
        "ұрыс",
        "жанжал",
        "конфликт",
        "ренжіт",
        "боқта",
        "мазақ",
        "қысым",
        "травля",
    ]

    def with_contact_guidance(base_text: str) -> str:
        urgency_block = ""
        if urgency == "high":
            urgency_block = (
                "🚨 Бұл жағдай шұғыл көрінеді. Қауіп сезілсе, бірден сенімді ересек адамға және "
                "мектеп әкімшілігіне хабарлас.\n\n"
            )
        return f"{urgency_block}{base_text}\n\n{build_contact_block(question)}\n{build_quality_footer(intent)}"

    if len(text.split()) <= SHORT_INPUT_WORDS_LIMIT:
        short_reply = build_short_input_response(question, intent)
        if AUTO_PLAN_ENABLED:
            short_reply = f"{build_micro_plan(intent)}\n\n{short_reply}"
        return with_contact_guidance(short_reply)

    if any(word in text for word in greeting_words):
        return with_contact_guidance(
            "Сәлем! Мен жергілікті AI көмекшімін 🤖\n"
            "Сұрағыңды нақты жаз: пән, мәселе немесе жағдай. "
            "Мен қадам-қадаммен көмектесемін."
        )

    if any(word in text for word in thanks_words):
        return with_contact_guidance(
            "Әрқашан көмектесуге дайынмын! Қажет болса, келесі сұрағыңды жаза бер."
        )

    if is_follow_up_question(question, previous_student_text):
        follow_up_text = (
            "Жалғастырайық. Қысқа әрі нақты көмектесу үшін бірін таңда:\n"
            "1) Түсінбеген жеріңді 1 сөйлеммен жаз\n"
            "2) Мысал есеп/жағдай жібер\n"
            "3) Менен «қадам-қадам» формат сұра\n\n"
            "Сонда дәл қазір саған керек нүктеден жалғастырамын."
        )
        if AUTO_PLAN_ENABLED:
            follow_up_text = f"{build_micro_plan(intent)}\n\n{follow_up_text}"
        return with_contact_guidance(follow_up_text)

    if is_support_risk_text(text):
        return with_contact_guidance(
            "Сені түсінемін, бұл өте маңызды жағдай.\n\n"
            "Қазір жасайтын қадамдар:\n"
            "1) Дәлелдерді сақта (скриншот, чат, уақыт)\n"
            "2) Сенімді ересек адамға бірден айт\n"
            "3) Мектепте директорға, психологқа немесе тәрбие ісі жөніндегі "
            "директор орынбасарына дереу хабарла\n"
            "4) Егер қауіп жоғары болса, шұғыл көмек қызметіне жүгін\n\n"
            "Қаласаң, мен сен үшін қысқа ресми хабарлама мәтінін дайындап беремін."
        )

    if any(word in text for word in emotional_words):
        return with_contact_guidance(
            "Қазір саған қиын екенін сезіп тұрмын. Сен жалғыз емессің.\n\n"
            "Жедел өзін-өзі қолдау:\n"
            "1) 4 рет терең тыныс ал\n"
            "2) Сенетін адамға бір хабарлама жаз\n"
            "3) Қысқа серуен немесе су іш\n\n"
            "Егер жағдай қайталанса, мектеп психологымен сөйлескен дұрыс."
        )

    if any(word in text for word in conflict_words):
        return with_contact_guidance(
            "Мұндай жағдайда сабырлы және дәл әрекет керек.\n\n"
            "Ұсыныс:\n"
            "1) Оқиғаны қысқа фактілермен жазып ал\n"
            "2) Куәгерлер болса, белгіле\n"
            "3) Сынып жетекшісі/психологқа жеткіз\n"
            "4) Қайталау болса, әкімшілікке ресми хабар бер"
        )

    if any(word in text for word in study_words):
        if previous_student_text and any(
            word in previous_student_text for word in study_words
        ):
            study_follow_up = (
                "Алдыңғы оқу сұрағыңды жалғастырайық.\n"
                "Енді тапсырманы мына форматта жіберші:\n"
                "• Берілгені\n"
                "• Нені табу керек\n"
                "• Қай жерде қиналдың\n\n"
                "Сонда мен нақты қадамдармен шығарып беремін."
            )
            if AUTO_PLAN_ENABLED:
                study_follow_up = f"{build_micro_plan(intent)}\n\n{study_follow_up}"
            return with_contact_guidance(study_follow_up)

        study_intro = (
            "Оқу сұрағы жақсы! Жоғары сапалы жауап үшін мынаны бер:\n"
            "1) Пән және тақырып\n"
            "2) Есеп/тапсырма шарты\n"
            "3) Сенің әрекетің (қай жерге дейін келдің)\n"
            "4) Нақты қай жерде тоқтап қалдың\n\n"
            "Сонда мен түсіндірме + қадамдық шешім + қысқа тексеру беремін."
        )
        if AUTO_PLAN_ENABLED:
            study_intro = (
                f"{build_micro_plan(intent)}\n\n{study_intro}\n\n"
                f"Нақтылау: {build_autonomous_clarifier(question, intent)}"
            )
        return with_contact_guidance(study_intro)

    if "?" in question or len(text.split()) >= 5:
        general_long = (
            "Сұрағыңды түсіндім. Дәл жауап беру үшін мына формат тиімді:\n"
            "1) Жағдай/контекст\n"
            "2) Нақты мәселе\n"
            "3) Қалаған нәтиже\n"
            "4) Уақыт/мерзім (егер бар болса)\n\n"
            "Мен жауапты қысқа жоспар + нақты әрекетке бөліп беремін."
        )
        if AUTO_PLAN_ENABLED:
            general_long = (
                f"{build_micro_plan(intent)}\n\n{general_long}\n\n"
                f"Нақтылау: {build_autonomous_clarifier(question, intent)}"
            )
        return with_contact_guidance(general_long)

    fallback = (
        "Мен түсіндім. Көбірек мәлімет берсең, нақты көмектесемін.\n"
        "Мысалы: «9-сынып, математика, квадрат теңдеу түсінбедім» немесе "
        "«сыныптастарым мазақтайды, не істеуім керек?»"
    )
    if AUTO_PLAN_ENABLED:
        fallback = (
            f"{build_micro_plan(intent)}\n\n{fallback}\n\n"
            f"Нақтылау: {build_autonomous_clarifier(question, intent)}"
        )
    return with_contact_guidance(fallback)


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                username TEXT,
                full_name TEXT,
                chat_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                text TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_user_id_id ON messages(user_id, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_chat_id_id ON messages(chat_id, id DESC)"
        )
        conn.commit()


def save_message(update: Update, role: str, text: str) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO messages (
                created_at, user_id, username, full_name, chat_id, role, text
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                user.id,
                user.username,
                user.full_name,
                chat.id,
                role,
                text,
            ),
        )
        conn.commit()


def get_recent_dialogue(user_id: int, limit: int = 10) -> list[tuple[str, str]]:
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT role, text
            FROM messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
    rows.reverse()
    return [(str(role), str(text)) for role, text in rows]


def build_main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[BTN_ASK_AI, BTN_WEB], [BTN_SAFETY, BTN_STUDY], [BTN_SUPPORT, BTN_PROFILE]],
        resize_keyboard=True,
        input_field_placeholder="Сұрағыңды осында жаз...",
    )


async def notify_admin(
    context: ContextTypes.DEFAULT_TYPE, update: Update, text: str, bot_answer: str | None = None
) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    topic = detect_topic(text)
    target_chat_id, route_reason = route_group_chat_id(topic)
    if not target_chat_id:
        return

    username = f"@{user.username}" if user.username else "жоқ"
    payload = (
        "📝 <b>Жаңа хабарлама</b>\n"
        f"📂 <b>Маршрут:</b> {escape(route_reason)}\n"
        f"👤 <b>Аты:</b> {escape(user.full_name)}\n"
        f"🆔 <b>User ID:</b> <code>{user.id}</code>\n"
        f"💬 <b>Chat ID:</b> <code>{chat.id}</code>\n"
        f"🔗 <b>Username:</b> {escape(username)}\n"
        f"✉️ <b>Мәтін:</b> {escape(text)}"
    )
    if bot_answer:
        payload += f"\n\n🤖 <b>Бот жауабы:</b>\n{escape(bot_answer[:3000])}"
    await context.bot.send_message(
        chat_id=target_chat_id, text=payload, parse_mode=ParseMode.HTML
    )


async def notify_critical_incident(
    context: ContextTypes.DEFAULT_TYPE, update: Update, text: str, bot_answer: str
) -> None:
    if not ADMIN_CHAT_ID:
        return

    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    reason = detect_risk_reason(text)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    username = f"@{user.username}" if user.username else "жоқ"

    report_text = (
        "ШҰҒЫЛ ИНЦИДЕНТ ЕСЕБІ\n"
        "===================\n"
        f"Уақыты: {timestamp}\n"
        f"Себебі: {reason}\n"
        f"Пайдаланушы аты: {user.full_name}\n"
        f"Username: {username}\n"
        f"User ID: {user.id}\n"
        f"Chat ID: {chat.id}\n"
        "\n"
        "ОҚУШЫНЫҢ ХАБАРЛАМАСЫ:\n"
        f"{text}\n\n"
        "БОТТЫҢ ЖАУАБЫ:\n"
        f"{bot_answer}\n"
    )

    report_file = BytesIO(report_text.encode("utf-8"))
    report_file.name = f"incident_{user.id}_{int(datetime.now(timezone.utc).timestamp())}.txt"

    caption = (
        "🚨 Шұғыл инцидент бойынша автоматты есеп\n"
        f"Себебі: {reason}\n"
        f"Жіберуші: {user.full_name} ({username})\n"
        f"User ID: {user.id}"
    )
    await context.bot.send_document(
        chat_id=ADMIN_CHAT_ID,
        document=report_file,
        caption=caption,
    )


async def ask_ai(question: str, user_id: int) -> str:
    history = get_recent_dialogue(user_id=user_id, limit=MAX_HISTORY_MESSAGES)
    short_needs_web = len(normalize_text(question).split()) <= SHORT_INPUT_WORDS_LIMIT
    web_context = await fetch_web_context(question) if (needs_web_search(question) or short_needs_web) else ""

    if USE_LOCAL_AI:
        base_answer = local_ai_response(question, history)
        if web_context:
            return (
                f"{base_answer}\n\n🌐 Интернеттен табылған қысқа мәлімет:\n"
                f"{web_context}\n\n"
                "Ескерту: бұл мәліметті ресми дереккөзбен тексерген дұрыс."
            )
        return base_answer

    if not AI_API_KEY:
        return (
            "Қазір AI қызметі бапталмаған.\n"
            "Әкімшіге AI_API_KEY орнатуды сұраңыз."
        )

    headers = {
        "Authorization": f"Bearer {AI_API_KEY}",
        "Content-Type": "application/json",
    }
    model_name = AI_MODEL
    if "api.openai.com" in AI_BASE_URL and model_name.startswith("openai/"):
        # OpenAI endpoint expects model names without provider prefix.
        model_name = model_name.split("/", 1)[1]

    messages_payload: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "Сен мектеп оқушыларына көмектесетін ассистентсің. "
                "Жауаптарды тек қазақ тілінде, түсінікті, жылы, "
                "қысқа және нақты бер. "
                "Егер буллинг/кибербуллинг, қауіп, психологиялық қысым "
                "немесе өзіне зиян келтіру қаупі туралы айтылса, "
                "эмпатия танытып, дереу қауіпсіздік қадамдарын айт: "
                "директорға, мектеп психологына немесе тәрбие ісі жөніндегі "
                "директор орынбасарына шұғыл хабарласуды міндетті түрде ұсын. "
                "Дағдарыс жағдайында жедел жәрдем мен сенім телефондарына "
                "жүгінуді ұсын. "
                "Жауап стилі: әрдайым қысқа автономды цикл қолдан: "
                "1) Қысқа жоспар, 2) Нақты әрекет, 3) Тексеру. "
                "Егер мәлімет жетпесе, бір нақтылау сұрағын қой және толық жауапты күтпей-ақ "
                "алдын ала пайдалы бағыт бер."
            ),
        }
    ]
    for role, text_item in history:
        if role == "student":
            messages_payload.append({"role": "user", "content": text_item})
        elif role == "assistant":
            messages_payload.append({"role": "assistant", "content": text_item})
    messages_payload.append({"role": "user", "content": question})
    if web_context:
        messages_payload.append(
            {
                "role": "system",
                "content": (
                    "Пайдаланушы сұрағы бойынша интернеттен табылған қысқа контекст: "
                    f"{web_context}. Осыны тек қосымша контекст ретінде қолдан."
                ),
            }
        )

    payload = {
        "model": model_name,
        "messages": messages_payload,
        "temperature": 0.4,
    }

    for attempt in range(AI_REQUEST_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=AI_HTTP_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    f"{AI_BASE_URL.rstrip('/')}/chat/completions",
                    headers=headers,
                    json=payload,
                )
            response.raise_for_status()
            data = response.json()
            content = data["choices"][0]["message"]["content"].strip()
            return content or "Кешір, жауап бос болып қалды. Сұрақты қайта жазып көр."
        except httpx.HTTPStatusError as exc:
            error_details = exc.response.text[:300]
            logger.error("AI HTTP error: %s | body=%s", exc, error_details)
            if attempt >= AI_REQUEST_RETRIES:
                return (
                    "AI сервисі сұранысты қабылдамады. "
                    "Модель атауын тексеріңіз (мысалы: gpt-4o-mini)."
                )
        except Exception as exc:
            logger.exception("AI request failed: %s", exc)
            if attempt >= AI_REQUEST_RETRIES:
                return "Қазір AI жауабы уақытша қолжетімсіз. Біраздан кейін қайталап көр."

        await asyncio.sleep(0.8 * (attempt + 1))

    return "Қазір AI жауабы уақытша қолжетімсіз. Біраздан кейін қайталап көр."


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = (
        "Сәлем! 👋 Мен мектепке арналған AI көмекші ботпын.\n\n"
        "✨ Жақсартылған мүмкіндіктер:\n"
        "• Сұрақтарға интеллектуалды жауап\n"
        "• Интернеттен қосымша мәлімет іздеу\n"
        "• Хабарламаларды тақырыпқа сай топтарға жіберу\n"
        "  - Буллинг/травля -> завучтар тобы\n"
        "  - Бағалар/оқу -> мұғалімдер тобы\n"
        "  - Серьезный қауіп -> директор+завучтар тобы\n\n"
        "Мен оқушыларға арналған AI көмекші ботпын.\n\n"
        "Не істей аламын:\n"
        "• Сабақ бойынша сұрақтарға жауап беру\n"
        "• Қысқа түсініктеме беру\n"
        "• Хабарламаларды журналға сақтау (кім не жазғанын тіркеу)"
    )
    await update.message.reply_text(message, reply_markup=build_main_keyboard())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Кез келген сұрақты жаза беріңіз — мен AI арқылы жауап беремін.\n"
        "Төмендегі батырмалармен тақырып таңдап, жылдам әрекет жасай аласыз.",
        reply_markup=build_main_keyboard(),
    )


async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    username = f"@{user.username}" if user.username else "жоқ"
    await update.message.reply_text(
        "👤 Профиль\n"
        f"• Аты: {user.full_name}\n"
        f"• Username: {username}\n"
        f"• ID: {user.id}",
        reply_markup=build_main_keyboard(),
    )


async def support(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    support_text = (
        "🆘 Егер өзіңізді жайсыз сезінсеңіз немесе көмек керек болса:\n"
        "1) Сынып жетекшісіне айтыңыз\n"
        "2) Мектеп психологына жазыңыз\n"
        "3) Тәрбие ісі жөніндегі директор орынбасарына хабарласыңыз\n"
        "4) Сенімді ересек адамға хабарласыңыз\n\n"
        f"{SUPPORT_ESCALATION_TEXT}\n\n"
        "Қаласаңыз, проблемаңызды осында жазыңыз — мен бағыт беруге тырысамын."
    )
    await update.message.reply_text(support_text, reply_markup=build_main_keyboard())


async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    save_message(update, role="student", text=text)

    if text == BTN_SUPPORT:
        await support(update, context)
        return
    if text == BTN_SAFETY:
        await update.message.reply_text(
            "Буллинг/қауіп жағдайын қысқаша жазыңыз. Мен шұғыл әрекет жоспарын беремін.",
            reply_markup=build_main_keyboard(),
        )
        return
    if text == BTN_STUDY:
        await update.message.reply_text(
            "Пән, тақырып және қай жері қиын екенін жазыңыз. Мен нақты түсіндіремін.",
            reply_markup=build_main_keyboard(),
        )
        return
    if text == BTN_WEB:
        await update.message.reply_text(
            "Интернеттен іздеу керек сұрақты жазыңыз 🌐",
            reply_markup=build_main_keyboard(),
        )
        return
    if text == BTN_PROFILE:
        await profile(update, context)
        return
    if text == BTN_ASK_AI:
        await update.message.reply_text(
            "Сұрағыңды жаза бер. Мен AI арқылы жауап беремін 👇",
            reply_markup=build_main_keyboard(),
        )
        return

    processing_msg = await update.message.reply_text("Ойланып жатырмын... ⏳")
    user_id = update.effective_user.id if update.effective_user else 0
    is_risk = is_support_risk_text(text)
    ai_answer = await ask_ai(text, user_id=user_id)
    if is_risk:
        ai_answer = f"{ai_answer}\n\n⚠️ {SUPPORT_ESCALATION_TEXT}"
    save_message(update, role="assistant", text=ai_answer)
    await notify_admin(context, update, text, bot_answer=ai_answer)
    if is_risk:
        await notify_critical_incident(context, update, text, bot_answer=ai_answer)
    try:
        await processing_msg.delete()
    except BadRequest:
        pass
    await update.message.reply_text(ai_answer, reply_markup=build_main_keyboard())


async def admin_logs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user:
        return
    if ADMIN_CHAT_ID and update.effective_user.id != ADMIN_CHAT_ID:
        await update.message.reply_text("Бұл команда тек әкімшіге арналған.")
        return

    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT created_at, full_name, username, user_id, role, text
            FROM messages
            ORDER BY id DESC
            LIMIT 15
            """
        ).fetchall()

    if not rows:
        await update.message.reply_text("Журнал бос.")
        return

    chunks = []
    for created_at, full_name, username, user_id, role, text in rows:
        username_value = f"@{username}" if username else "жоқ"
        chunks.append(
            f"[{created_at}] {full_name} ({username_value}, id={user_id}) | {role}: {text}"
        )

    response = "Соңғы 15 жазба:\n\n" + "\n\n".join(chunks)
    await update.message.reply_text(response[:4000])


def main() -> None:
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN жоқ. .env файлын тексеріңіз.")

    init_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("logs", admin_logs))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))

    logger.info("Bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
