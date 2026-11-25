"""Shared configuration: sources, defaults, ids and timestamps."""
from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any

VERSION = "0.1.0"

DEFAULT_THRESHOLD = 5
DEFAULT_SETTINGS: dict[str, Any] = {
    "threshold": DEFAULT_THRESHOLD,
    "default_source": "new_cet4",
    "default_mode": "auto",
    "default_interval": 6,
    "default_repeat": 1,
}

# A source combines a vocabulary level with a book.
# The order here is the order shown in the UI.
SOURCES: list[dict[str, str]] = [
    {"id": "new_cet4", "name": "四级", "level": "cet4", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_cet6", "name": "六级", "level": "cet6", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_cet6_new", "name": "六级新增", "level": "cet6_new", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_ielts", "name": "雅思", "level": "ielts", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_cet4_listening", "name": "四级听力", "level": "cet4_listening", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_cet6_listening", "name": "六级听力", "level": "cet6_listening", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "new_all", "name": "全部词库", "level": "all", "book": "new",
     "desc": "每遍练完未掌握的词，自动开始下一遍"},
    {"id": "wrong_all", "name": "错题本", "level": "all", "book": "wrong",
     "desc": "答错过、且还没掌握的词"},
    {"id": "wrong_ielts", "name": "雅思·错题本", "level": "ielts", "book": "wrong",
     "desc": "雅思词库里答错过、且还没掌握的词"},
    {"id": "all_cet4", "name": "四级·全部词库", "level": "cet4", "book": "all",
     "desc": "包含已掌握词，用于总复习"},
    {"id": "all_cet6", "name": "六级·全部词库", "level": "cet6", "book": "all",
     "desc": "包含已掌握词，用于总复习"},
    {"id": "all_ielts", "name": "雅思·全部词库", "level": "ielts", "book": "all",
     "desc": "收录 ECDICT 标为雅思的单词，含已掌握词"},
    {"id": "all_cet4_listening", "name": "四级听力·全部词库", "level": "cet4_listening", "book": "all",
     "desc": "四级听力词频表，含已掌握词"},
    {"id": "all_cet6_listening", "name": "六级听力·全部词库", "level": "cet6_listening", "book": "all",
     "desc": "六级听力词频表，含已掌握词"},
    {"id": "all_all", "name": "全部词库", "level": "all", "book": "all",
     "desc": "所有词库，包含已掌握词"},
]
DEFAULT_SOURCE = "new_cet4"

LEVEL_NAMES = {
    "all": "全部",
    "cet4": "四级",
    "cet6": "六级",
    "cet6_new": "六级新增",
    "ielts": "雅思",
    "cet4_listening": "四级听力",
    "cet6_listening": "六级听力",
}

SOURCES.extend(
    {"id": f"review_{level}", "name": f"{label}·复习本", "level": level, "book": "review",
     "desc": "答对过并仍在巩固的词，已掌握词到期再练"}
    for level, label in LEVEL_NAMES.items()
)
SOURCE_BY_ID: dict[str, dict[str, str]] = {source["id"]: source for source in SOURCES}

SESSION_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
WORD_KEY_RE = re.compile(r"^[a-z][a-z'’\-]*$")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def random_seed() -> int:
    return secrets.randbelow(900_000) + 100_000


def new_session_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(2)}"


def is_valid_session_id(value: str) -> bool:
    return bool(SESSION_ID_RE.match(value or ""))


def normalize_word_key(word: str) -> str:
    return (word or "").strip().lower()
