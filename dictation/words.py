"""Vocabulary loading, source filtering and frequency order."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Iterable

from .config import SOURCES, SOURCE_BY_ID, normalize_word_key
from .sampling import frequency_key
from .store import read_json
from .wordbooks import load_books, summarize_book

LISTENING_LEVELS = {"cet4_listening": "cet4", "cet6_listening": "cet6"}


class WordRepository:
    def __init__(self, data_dir: str | Path, *, builtin_path: Path | None = None):
        self.data_dir = Path(data_dir)
        path = builtin_path if builtin_path is not None else self.data_dir / "words.json"
        if not path.exists():
            raise FileNotFoundError(
                f"找不到词库 {path}，请先运行：python tools/build_words.py"
            )
        data = read_json(path, {}) or {}
        self.meta: dict[str, Any] = data.get("meta") or {}
        raw_words = data.get("words") or []
        self.words: list[dict[str, Any]] = []
        self.by_word: dict[str, dict[str, Any]] = {}
        for raw in raw_words:
            if not isinstance(raw, dict) or not raw.get("word"):
                continue
            entry = {
                "word": str(raw["word"]).strip(),
                "phonetic": str(raw.get("phonetic") or ""),
                "translation": str(raw.get("translation") or ""),
                "frq": int(raw.get("frq") or 0),
                "bnc": int(raw.get("bnc") or 0),
                "tags": list(raw.get("tags") or []),
            }
            key = normalize_word_key(entry["word"])
            if not key or key in self.by_word:
                continue
            self.by_word[key] = entry
            self.words.append(entry)
        frequency = read_json(path.with_name("listening_frequency.json"), {}) or {}
        self.listening_words = {
            level: [
                {**self.by_word[word], "listening_frequency": count, "listening_papers": papers}
                for word, count, papers in frequency.get(band, {}).get("words", [])
                if word in self.by_word
            ]
            for level, band in LISTENING_LEVELS.items()
        }
        self.custom_books: list[dict[str, Any]] = []
        self.custom_by_id: dict[str, dict[str, Any]] = {}
        self.custom_words: list[dict[str, Any]] = []
        self.custom_by_word: dict[str, dict[str, Any]] = {}
        self.reload_custom()

    # ------------------------------------------------------------------
    # custom wordbooks
    # ------------------------------------------------------------------
    def reload_custom(self) -> None:
        self.custom_books = load_books(self.data_dir)
        self.custom_by_id = {book["id"]: book for book in self.custom_books}
        self.custom_words = [
            word
            for book in self.custom_books
            for word in (book.get("words") or [])
            if isinstance(word, dict) and word.get("word")
        ]
        self.custom_by_word = {}
        for word in self.custom_words:
            key = normalize_word_key(word["word"])
            if key:
                self.custom_by_word[key] = word

    def custom_source_info(self, source_id: str) -> dict[str, Any] | None:
        if not isinstance(source_id, str):
            return None
        mode = None
        book_id = ""
        if source_id.startswith("custom_new:"):
            mode = "new"
            book_id = source_id.split(":", 1)[1]
        elif source_id.startswith("custom_review:"):
            mode = "review"
            book_id = source_id.split(":", 1)[1]
        elif source_id.startswith("custom_all:"):
            mode = "all"
            book_id = source_id.split(":", 1)[1]
        if mode is None or not book_id:
            return None
        book = self.custom_by_id.get(book_id)
        if not book:
            return None
        suffix = {"new": "", "review": "·复习本", "all": "·全部"}[mode]
        desc = {
            "new": "每遍练完未掌握的词，自动开始下一遍",
            "review": "答对过并仍在巩固的词，已掌握词到期再练",
            "all": "导入的自定义词本（含已掌握）",
        }[mode]
        return {
            "id": source_id,
            "name": f"自定义·{book.get('name', book_id)}{suffix}",
            "level": f"custom:{book_id}",
            "book": "custom",
            "desc": desc,
            "mode": mode,
            "custom_id": book_id,
        }

    def source_info(self, source_id: str) -> dict[str, Any] | None:
        built_in = SOURCE_BY_ID.get(source_id)
        if built_in is not None:
            return built_in
        return self.custom_source_info(source_id)

    def custom_book_summaries(self, progress: Any | None = None) -> list[dict[str, Any]]:
        return [summarize_book(book, progress) for book in self.custom_books]

    def has_custom_word(self, word: str) -> bool:
        return normalize_word_key(word) in self.custom_by_word

    def all_words(self) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {
            normalize_word_key(word["word"]): word for word in self.words
        }
        merged.update(self.custom_by_word)
        return list(merged.values())

    # ------------------------------------------------------------------
    # levels
    # ------------------------------------------------------------------
    def level_words(self, level: str) -> list[dict[str, Any]]:
        if level == "all":
            return self.all_words()
        if level == "builtin":
            return list(self.words)
        if level in self.listening_words:
            return self.listening_words[level]
        if level in {"cet4", "cet6", "ielts"}:
            return [w for w in self.words if level in w["tags"]]
        if level == "cet6_new":
            return [w for w in self.words if "cet6" in w["tags"] and "cet4" not in w["tags"]]
        if level.startswith("custom:"):
            book = self.custom_by_id.get(level.split(":", 1)[1])
            if book:
                return list(book.get("words") or [])
        raise ValueError(f"未知词库级别：{level}")

    def catalog_words(self, level: str) -> list[dict[str, Any]]:
        if level == "all":
            return self.all_words()
        return self.level_words(level)

    def catalog_levels(self) -> list[str]:
        return (
            ["all", "builtin", "cet4", "cet6", "cet6_new", "ielts", *LISTENING_LEVELS]
            + [f"custom:{book['id']}" for book in self.custom_books]
        )

    def level_counts(self) -> dict[str, int]:
        counts = {"all": len(self.words), "cet4": 0, "cet6": 0, "cet6_new": 0, "ielts": 0}
        for w in self.words:
            tags = w["tags"]
            if "cet4" in tags:
                counts["cet4"] += 1
            if "cet6" in tags:
                counts["cet6"] += 1
                if "cet4" not in tags:
                    counts["cet6_new"] += 1
            if "ielts" in tags:
                counts["ielts"] += 1
        return counts

    # ------------------------------------------------------------------
    # pools
    # ------------------------------------------------------------------
    def source_pool(self, source_id: str, progress: Any | None = None) -> list[dict[str, Any]]:
        source = self.source_info(source_id)
        if source is None:
            raise ValueError(f"未知词库来源：{source_id}")
        return self._book_pool(source["level"], source.get("mode") or source["book"], progress)

    def _book_pool(self, level: str, book: str, progress: Any | None) -> list[dict[str, Any]]:
        base = self.level_words(level)
        if progress is None:
            return [] if book in {"wrong", "review"} else base
        if book == "all":
            return [word for word in base if not progress.is_familiar(word["word"])]
        return [
            word for word in base
            if progress.in_book(book, word["word"])
            and (book != "review" or not progress.is_mastered(word["word"]))
        ]

    def practice_pools(
        self, level: str, book: str, progress: Any | None, today: date,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int | None]:
        regular = self._book_pool(level, book, progress)
        pass_number = None
        if book in {"new", "review"}:
            source = f"{book}_{level}"
            if level.startswith("custom:"):
                source = f"custom_{book}:{level.split(':', 1)[1]}"
            pass_number, played = progress.practice_passes.get(source, (1, set())) if progress else (1, set())
            remaining = [word for word in regular if normalize_word_key(word["word"]) not in played]
            if remaining:
                regular = remaining
            elif regular:
                pass_number += 1
        due = self.due_reviews(level, progress, today) if book in {"review", "all"} and progress is not None else []
        if due and book == "all":
            due_keys = {normalize_word_key(word["word"]) for word in due}
            regular = [word for word in regular if normalize_word_key(word["word"]) not in due_keys]
        return regular, due, pass_number

    def notebook_words(
        self, level: str, book: str, progress: Any, today: date,
    ) -> tuple[list[dict[str, Any]], int | None]:
        if book == "new":
            regular, due, pass_number = self.practice_pools(level, book, progress, today)
            return due + regular, pass_number
        return [word for word in self.catalog_words(level) if progress.in_book(book, word["word"])], None

    def due_reviews(self, level: str, progress: Any, today: date) -> list[dict[str, Any]]:
        due = []
        for word in self.level_words(level):
            state = progress.state(word["word"])
            if state and not state.familiar and state.review_on and state.review_on <= today:
                due.append((state.review_on, word))
        due.sort(key=lambda entry: (entry[0], normalize_word_key(entry[1]["word"])))
        return [word for _, word in due]

    def source_counts(self, progress: Any | None = None) -> list[dict[str, Any]]:
        today = date.today()
        sources = list(SOURCES)
        for book in self.custom_books:
            for mode in ("new", "review", "all"):
                source = self.custom_source_info(f"custom_{mode}:{book['id']}")
                if source:
                    sources.append(source)
        result = []
        for source in sources:
            level = source["level"]
            book = source.get("mode") or source["book"]
            regular, due, pass_number = self.practice_pools(level, book, progress, today)
            review_source = (
                f"custom_review:{source['custom_id']}" if source["book"] == "custom"
                else f"review_{level}"
            )
            result.append({
                **source, "count": len(regular) + len(due), "review_due": len(due),
                "review_source": review_source, "practice_pass": pass_number,
            })
        return result

    def total_count(self) -> int:
        return len(self.words)

    def catalog_keys(self) -> set[str]:
        return self.by_word.keys() | self.custom_by_word.keys()

    def catalog_total_count(self) -> int:
        return len(self.catalog_keys())

    def get(self, word: str) -> dict[str, Any] | None:
        key = normalize_word_key(word)
        return self.by_word.get(key) or self.custom_by_word.get(key)

    def filter_level(self, words: Iterable[dict[str, Any]], level: str) -> list[dict[str, Any]]:
        allowed = {id(w) for w in self.level_words(level)}
        return [w for w in words if id(w) in allowed]


def public_word(word: dict[str, Any], n: int) -> dict[str, Any]:
    """Strip the answer key before sending a word to the browser."""
    return {
        "n": n,
        "word": word["word"],
        "phonetic": word.get("phonetic", ""),
        "frq": word.get("frq", 0),
    }


def review_word(word: dict[str, Any], state: Any | None = None) -> dict[str, Any]:
    data = {
        "word": word["word"],
        "phonetic": word.get("phonetic", ""),
        "translation": word.get("translation", ""),
        "frq": word.get("frq", 0),
        "bnc": word.get("bnc", 0),
        "tags": word.get("tags", []),
    }
    if "listening_frequency" in word:
        data["listening_frequency"] = word["listening_frequency"]
        data["listening_papers"] = word["listening_papers"]
    if state is not None:
        data.update({
            "streak": state.streak,
            "wrong_count": state.wrong_count,
            "total_seen": state.total_seen,
            "total_correct": state.total_correct,
            "mastered": state.mastered,
            "last_seen": state.last_seen,
            "last_result": state.last_result,
            "review_on": state.review_on.isoformat() if state.review_on else None,
            "review_due": bool(state.review_on and state.review_on <= date.today()),
            "relearning": state.relearning,
            "familiar": state.familiar,
        })
    return data
