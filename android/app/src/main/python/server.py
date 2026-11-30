#!/usr/bin/env python3
"""Local HTTP server for the dictation app.

Run:
    python server.py --open
The server binds to 127.0.0.1 only.  All data lives under ./data.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

FROZEN = bool(getattr(sys, "frozen", False))
APP_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _writable_dir(candidate: Path) -> bool:
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def default_data_dir() -> Path:
    """Writable data directory.

    Script mode keeps the historical ``<repo>/data``.  Frozen mode prefers a
    ``data`` folder next to the exe (portable), then ``%APPDATA%/Dictation/data``.
    """
    if not FROZEN:
        return ROOT / "data"
    candidates = [
        Path(sys.executable).resolve().parent / "data",
        Path(os.environ.get("APPDATA") or Path.home()) / "Dictation" / "data",
    ]
    for candidate in candidates:
        if _writable_dir(candidate):
            return candidate
    return candidates[-1]


def ensure_seed_file(data_dir: Path) -> None:
    """Copy available bundled vocabulary data into a new data directory."""
    for name in ("words.json", "listening_frequency.json"):
        seed = APP_ROOT / "data" / name
        target = data_dir / name
        if seed.is_file() and not target.exists():
            data_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(seed, target)

from dictation import __version__, ai, mysql, mysql_user, wordbooks  # noqa: E402
from dictation.checking import (  # noqa: E402
    apply_result,
    book_counts,
    build_progress,
    pending_sessions,
    report_markdown,
    session_summary,
)
from dictation.config import (  # noqa: E402
    DEFAULT_SOURCE,
    SOURCE_BY_ID,
    is_valid_session_id,
    new_session_id,
    normalize_word_key,
    now_iso,
    random_seed,
)
from dictation.sampling import frequency_key, sample_words, take_pool  # noqa: E402
from dictation.sheet import build_sheet, effective_heard, played_numbers  # noqa: E402
from dictation.store import (  # noqa: E402
    archive_learning,
    ensure_dirs,
    list_sessions,
    load_answers,
    load_check,
    load_familiar_words,
    load_session,
    load_settings,
    reset_word,
    save_answers,
    save_session,
    save_settings,
)
from dictation.words import WordRepository, public_word, review_word  # noqa: E402

MAX_BODY = 4 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class App:
    def __init__(self, data_dir: Path, web_dir: Path, owner: str = "local",
                 ai_data_dir: Path | None = None, *, builtin_words: Path | None = None):
        self.data_dir = data_dir.resolve()
        self.web_dir = web_dir.resolve()
        self.owner = owner
        self.ai_data_dir = Path(ai_data_dir).resolve() if ai_data_dir else self.data_dir
        self.ai_shared = self.ai_data_dir != self.data_dir
        ensure_dirs(self.data_dir)
        self.words = WordRepository(self.data_dir, builtin_path=builtin_words)
        if owner == "local":
            self.mysql = mysql.MySQLStore(self.data_dir)
        else:
            self.mysql = mysql_user.UserMySQLStore(self.data_dir, owner)
        self.lock = threading.Lock()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def settings(self) -> dict[str, Any]:
        return load_settings(self.data_dir)

    def _mirror(self, method: str, *args: Any) -> None:
        """Best-effort JSON -> MySQL mirror; never break the local app."""
        try:
            getattr(self.mysql, method)(*args)
        except Exception as exc:  # noqa: BLE001
            try:
                self.mysql.record_error(f"{method}: {exc}")
            except Exception:
                pass

    def progress(self, exclude_session_id: str | None = None):
        return build_progress(self.data_dir, exclude_session_id=exclude_session_id)

    def counts(self, progress=None) -> dict[str, Any]:
        progress = progress or self.progress()
        keys = self.words.catalog_keys()
        return book_counts(progress, len(keys), catalog_keys=keys)

    def public_session(self, session: dict[str, Any]) -> dict[str, Any]:
        data = {
            "id": session["id"],
            "created_at": session.get("created_at"),
            "source": session.get("source"),
            "source_name": session.get("source_name"),
            "level": session.get("level"),
            "book": session.get("book"),
            "seed": session.get("seed"),
            "count": session.get("count"),
            "heard_count": session.get("heard_count") or 0,
            "review_count": session.get("review_count") or 0,
            "practice_pass": session.get("practice_pass"),
            "effective_heard": effective_heard(session),
            "played_numbers": sorted(played_numbers(session)),
            "pool_requested": session.get("pool_requested"),
            "pool_available": session.get("pool_available"),
            "pool_size": session.get("pool_size"),
            "order": session.get("order"),
            "mode": session.get("mode"),
            "interval": session.get("interval"),
            "repeat": session.get("repeat"),
            "threshold": session.get("threshold"),
            "words": [public_word(w, int(w.get("n") or i + 1)) for i, w in enumerate(session.get("words") or [])],
        }
        return data

    def pronunciation_pack(self) -> str | None:
        root = self.web_dir / "pronunciation"
        try:
            manifest = json.loads((root / "jenny-v1" / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if (
            isinstance(manifest, dict)
            and manifest.get("voice") == "en-US-JennyNeural"
            and type(manifest.get("clips")) is int
            and manifest["clips"] == len(self.words.words) > 0
        ):
            return "jenny-v1"
        return "us-v1" if (root / "us-v1").is_dir() else None

    def state(self) -> dict[str, Any]:
        progress = self.progress()
        counts = self.counts(progress)
        settings = self.settings()
        sessions = list_sessions(self.data_dir)
        recent = [session_summary(self.data_dir, s) for s in sessions[:8]]
        pronunciation_pack = self.pronunciation_pack()
        return {
            "version": __version__,
            "server_time": now_iso(),
            "meta": self.words.meta,
            "word_counts": self.words.level_counts(),
            "stats": counts,
            "settings": settings,
            "sources": self.words.source_counts(progress),
            "recent_sessions": recent,
            "pending": pending_sessions(self.data_dir),
            "ai": ai.ai_status(self.ai_data_dir),
            "pronunciation_audio": pronunciation_pack is not None,
            "pronunciation_pack": pronunciation_pack,
            "wordbooks": self.words.custom_book_summaries(progress),
            "mysql": self.mysql.status(),
        }

    # ------------------------------------------------------------------
    # sessions
    # ------------------------------------------------------------------
    def create_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        source_id = str(payload.get("source") or self.settings().get("default_source") or DEFAULT_SOURCE)
        source = self.words.source_info(source_id)
        if source is None:
            raise ApiError(400, f"未知词库来源：{source_id}")
        try:
            pool_requested = int(payload.get("pool") or 0)
            count_requested = int(payload.get("count") or 50)
            seed = int(payload.get("seed") or 0) if "seed" in payload else None
            interval = int(payload.get("interval") or 6)
            repeat = int(payload.get("repeat") or 1)
        except (TypeError, ValueError):
            raise ApiError(400, "数字参数格式不正确")
        order = str(payload.get("order") or ("frequency" if seed is None else "random"))
        mode = str(payload.get("mode") or "auto")
        if order not in {"random", "frequency", "alpha"}:
            raise ApiError(400, "order 只能是 random / frequency / alpha")
        if mode not in {"auto", "manual"}:
            raise ApiError(400, "mode 只能是 auto / manual")
        if not 1 <= count_requested <= 500:
            raise ApiError(400, "听写数量需在 1–500 之间")
        if not 0 <= pool_requested <= 100000:
            raise ApiError(400, "候选池数量需在 0–100000 之间（0 表示全部）")
        if seed is not None and not 0 <= seed <= 999_999_999:
            raise ApiError(400, "种子需在 1–999999999 之间")
        interval = max(1, min(30, interval))
        repeat = 2 if repeat == 2 else 1

        progress = self.progress()
        created_at = now_iso()
        pool_all, due, pass_number = self.words.practice_pools(
            source["level"], source.get("mode") or source["book"], progress,
            date.fromisoformat(created_at[:10]),
        )
        review_words = due[:count_requested]
        candidate = take_pool(pool_all, pool_requested)
        regular_count = min(count_requested - len(review_words), len(candidate))
        actual_count = len(review_words) + regular_count
        if not actual_count:
            raise ApiError(409, "当前来源没有可听的词。可以切换词库、复习本，或查看下次复习日期。")
        if seed == 0:
            seed = random_seed()
        if seed is None:
            regular_words = candidate[:regular_count]
            if order == "alpha":
                regular_words.sort(key=lambda word: word["word"].lower())
        else:
            regular_words = sample_words(candidate, regular_count, seed, order=order) if regular_count else []
        selected = [dict(word, n=n) for n, word in enumerate(review_words + regular_words, 1)]
        settings = self.settings()
        session = {
            "id": new_session_id(),
            "created_at": created_at,
            "app_version": __version__,
            "source": source_id,
            "source_name": source["name"],
            "practice_pass": pass_number,
            "level": source["level"],
            "book": source["book"],
            "seed": seed,
            "order": order,
            "mode": mode,
            "interval": interval,
            "repeat": repeat,
            "threshold": int(settings.get("threshold") or 5),
            "pool_requested": pool_requested,
            "pool_available": len(pool_all),
            "pool_size": len(candidate),
            "count_requested": count_requested,
            "count": actual_count,
            "review_count": len(review_words),
            "heard_count": 0,
            "words": selected,
        }
        warnings: list[str] = []
        if actual_count < count_requested:
            warnings.append(
                f"本轮可安排 {actual_count} 个词（原计划 {count_requested} 个）。"
            )
        if pool_requested and len(pool_all) < pool_requested:
            warnings.append(f"当前常规候选只有 {len(pool_all)} 个词，已按实际数量取池。")
        with self.lock:
            save_session(self.data_dir, session)
        self._mirror("mirror_session", session)
        return {
            "session": self.public_session(session),
            "warnings": warnings,
            "generated_seed": seed,
        }

    def session_detail(self, session_id: str) -> dict[str, Any]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        detail = self.public_session(session)
        answers = load_answers(self.data_dir, session_id)
        detail["answers"] = answers["answers"] if answers else {}
        detail["has_answers"] = bool(answers)
        detail["status"] = session_summary(self.data_dir, session)["status"]
        check = load_check(self.data_dir, session_id)
        detail["has_check"] = bool(check)
        if check:
            detail["check_summary"] = check.get("summary")
            detail["report_available"] = True
        return detail

    def update_heard(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            heard = int(payload.get("heard_count") or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "heard_count 必须是数字")
        recorded = payload.get("played_numbers")
        if "played_numbers" in payload and (
            not isinstance(recorded, list) or any(type(n) is not int for n in recorded)
        ):
            raise ApiError(400, "played_numbers 必须是整数数组")
        with self.lock:
            session = load_session(self.data_dir, session_id)
            if not session:
                raise ApiError(404, "找不到这个场次")
            count = len(session.get("words") or [])
            if recorded is not None:
                session["played_numbers"] = sorted(
                    played_numbers(session) | {n for n in recorded if 1 <= n <= count}
                )
            session["heard_count"] = max(int(session.get("heard_count") or 0), min(heard, count))
            save_session(self.data_dir, session)
        self._mirror("mirror_session", session)
        return {"heard_count": session["heard_count"], "effective_heard": effective_heard(session)}

    def save_answers(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        if load_check(self.data_dir, session_id):
            raise ApiError(409, "这一轮已经检查过了，不能修改答案。需要重查请让 AI 重新检查。")
        raw = payload.get("answers")
        if not isinstance(raw, dict):
            raise ApiError(400, "answers 必须是 {题号: 答案} 的对象")
        answers: dict[str, str] = {}
        for key, value in raw.items():
            key_text = str(key)
            if not key_text.isdigit():
                continue
            n = int(key_text)
            if n < 1 or n > int(session.get("count") or 0):
                continue
            text = str(value or "").strip()
            if len(text) > 500:
                text = text[:500]
            answers[str(n)] = text
        with self.lock:
            paths = save_answers(self.data_dir, session, answers)
        self._mirror("mirror_answers", session_id, answers)
        return {
            "answers": answers,
            "paths": paths,
            "command": f"检查 {session_id}",
            "heard_count": session.get("heard_count"),
        }

    def sheet(self, session_id: str, filled: bool) -> tuple[str, str]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        answers = {}
        if filled:
            loaded = load_answers(self.data_dir, session_id)
            answers = loaded["answers"] if loaded else {}
        text = build_sheet(session, answers=answers or None)
        return text, f"dictation-sheet-{session_id}.md"

    def report(self, session_id: str) -> dict[str, Any]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        check = load_check(self.data_dir, session_id)
        if not check:
            raise ApiError(404, "这一轮还没有检查记录")
        return {
            "check": check,
            "session": self.public_session(session),
            "markdown": report_markdown(session, check),
        }

    def retry_wrong(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        check = load_check(self.data_dir, session_id)
        if not check:
            raise ApiError(409, "这一轮还没有检查记录，不能生成本轮错题")
        wrong_items = [
            item for item in (check.get("items") or [])
            if item.get("verdict") != "correct"
        ]
        if not wrong_items:
            raise ApiError(409, "本轮没有错题，全部正确。")
        original_words = {str(word.get("n")): word for word in (session.get("words") or [])}
        familiar = load_familiar_words(self.data_dir)
        words = []
        for word in wrong_items:
            n = str(word.get("n"))
            original = original_words.get(n, {})
            text = str(word.get("word") or original.get("word") or "").strip()
            if not text or normalize_word_key(text) in familiar:
                continue
            words.append({
                "n": len(words) + 1,
                "word": text,
                "phonetic": str(word.get("phonetic") or original.get("phonetic") or ""),
                "translation": str(word.get("expected") or original.get("translation") or ""),
                "frq": int(original.get("frq") or 0),
                "bnc": int(original.get("bnc") or 0),
                "tags": list(original.get("tags") or ["retry"]),
            })
        if not words:
            raise ApiError(409, "本轮错题没有可重听的单词")
        try:
            interval = int(payload.get("interval") or session.get("interval") or 6)
            repeat = int(payload.get("repeat") or session.get("repeat") or 1)
        except (TypeError, ValueError):
            raise ApiError(400, "数字参数格式不正确")
        mode = str(payload.get("mode") or session.get("mode") or "auto")
        if mode not in {"auto", "manual"}:
            raise ApiError(400, "mode 只能是 auto / manual")
        interval = max(1, min(30, interval))
        repeat = 2 if repeat == 2 else 1
        source_name = f"本轮错题 · {session.get('source_name') or '听写'}"
        new_session = {
            "id": new_session_id(),
            "created_at": now_iso(),
            "app_version": __version__,
            "source": "retry_wrong",
            "source_name": source_name,
            "level": "retry",
            "book": "wrong",
            "order": "original",
            "mode": mode,
            "interval": interval,
            "repeat": repeat,
            "threshold": int(self.settings().get("threshold") or 5),
            "pool_requested": len(words),
            "pool_available": len(words),
            "pool_size": len(words),
            "count_requested": len(words),
            "count": len(words),
            "heard_count": 0,
            "words": words,
        }
        with self.lock:
            save_session(self.data_dir, new_session)
        self._mirror("mirror_session", new_session)
        return {
            "session": self.public_session(new_session),
            "from_session": session_id,
            "wrong_count": len(words),
        }

    # ------------------------------------------------------------------
    # AI grading
    # ------------------------------------------------------------------
    def ai_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.ai_shared:
            raise ApiError(403, "服务器统一提供 AI Key，账号不需要个人设置")
        try:
            ai.save_ai_settings(
                self.ai_data_dir,
                api_key=payload.get("api_key"),
                model=payload.get("model"),
                base_url=payload.get("base_url"),
                clear=bool(payload.get("clear")),
            )
        except ValueError as exc:
            raise ApiError(400, str(exc))
        return {"ok": True, "ai": ai.ai_status(self.ai_data_dir)}

    def ai_test(self) -> dict[str, Any]:
        try:
            result = ai.test_connection(self.ai_data_dir)
        except ai.AiError as exc:
            raise ApiError(502, str(exc))
        return result

    def ai_check(self, session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        session = load_session(self.data_dir, session_id)
        if not session:
            raise ApiError(404, "找不到这个场次")
        if load_check(self.data_dir, session_id):
            raise ApiError(409, "这一轮已经检查过了。需要重新判卷，请让 AI 助手复核或先重置本轮记录。")
        raw = payload.get("answers")
        if isinstance(raw, dict):
            # Reuse the normal answer validation/save path.
            self.save_answers(session_id, {"answers": raw})
        loaded = load_answers(self.data_dir, session_id)
        answers = loaded["answers"] if loaded else {}
        if not any(str(value).strip() for value in answers.values()):
            raise ApiError(400, "还没有填写答案，请先填写或批量粘贴。")
        try:
            result = ai.grade_session(
                self.ai_data_dir,
                session,
                answers,
                threshold=int(self.settings().get("threshold") or 5),
                history_dir=self.data_dir,
            )
        except ai.AiError as exc:
            raise ApiError(502, str(exc))
        with self.lock:
            keys = self.words.catalog_keys()
            applied = apply_result(self.data_dir, session, result, len(keys), catalog_keys=keys)
        self._mirror("mirror_check", applied)
        self._mirror("mirror_session", session)
        self._mirror("mirror_answers", session_id, answers)
        detail = self.session_detail(session_id)
        return {
            "check": applied,
            "session": detail,
            "markdown": report_markdown(session, applied),
            "ai": ai.ai_status(self.ai_data_dir),
        }

    # ------------------------------------------------------------------
    # custom wordbooks
    # ------------------------------------------------------------------
    def wordbook_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        content = payload.get("content")
        if not isinstance(content, str):
            raise ApiError(400, "缺少文件内容（content）")
        filename = str(payload.get("filename") or "")
        name = payload.get("name")
        try:
            parsed = wordbooks.parse_import(
                content,
                filename=filename,
                name_override=str(name) if name else None,
            )
            book = wordbooks.save_book(self.data_dir, parsed)
        except wordbooks.WordbookError as exc:
            raise ApiError(400, str(exc))
        self.words.reload_custom()
        self._mirror("mirror_wordbook", book)
        progress = self.progress()
        return {
            "ok": True,
            "book": wordbooks.summarize_book(book, progress),
            "wordbooks": self.words.custom_book_summaries(progress),
        }

    def wordbook_delete(self, payload: dict[str, Any]) -> dict[str, Any]:
        book_id = str(payload.get("id") or "")
        try:
            deleted = wordbooks.delete_book(self.data_dir, book_id)
        except wordbooks.WordbookError as exc:
            raise ApiError(400, str(exc))
        self.words.reload_custom()
        self._mirror("delete_wordbook", book_id)
        progress = self.progress()
        return {
            "ok": True,
            "deleted": deleted,
            "wordbooks": self.words.custom_book_summaries(progress),
        }

    def wordbook_template(self, fmt: str) -> tuple[str, str, str]:
        if str(fmt).lower() == "csv":
            return wordbooks.template_csv(), "wordbook-template.csv", "text/csv; charset=utf-8"
        return wordbooks.template_json(), "wordbook-template.json", "application/json; charset=utf-8"

    # ------------------------------------------------------------------
    # books / history
    # ------------------------------------------------------------------
    def books(self, query: dict[str, list[str]]) -> dict[str, Any]:
        book = (query.get("book") or ["new"])[0]
        level = (query.get("level") or ["all"])[0]
        sort = (query.get("sort") or ["frq"])[0]
        q = (query.get("q") or [""])[0].strip().lower()
        try:
            page = max(1, int((query.get("page") or ["1"])[0]))
            page_size = int((query.get("page_size") or ["50"])[0])
        except ValueError:
            raise ApiError(400, "分页参数格式不正确")
        page_size = max(10, min(200, page_size))
        if book not in {"new", "review", "wrong", "mastered", "all"}:
            raise ApiError(400, "book 只能是 new / review / wrong / mastered / all")
        if level not in self.words.catalog_levels():
            raise ApiError(400, "level 参数不正确")
        progress = self.progress()
        base, pass_number = self.words.notebook_words(level, book, progress, date.today())
        filtered = []
        for word in base:
            if q and q not in word["word"].lower() and q not in word["translation"].lower():
                continue
            filtered.append(word)
        if sort == "alpha":
            filtered.sort(key=lambda w: w["word"].lower())
        elif sort == "wrong":
            filtered.sort(key=lambda w: (-(progress.state(w["word"]).wrong_count if progress.state(w["word"]) else 0), w["word"].lower()))
        elif sort == "streak":
            filtered.sort(key=lambda w: (-(progress.state(w["word"]).streak if progress.state(w["word"]) else 0), w["word"].lower()))
        else:
            filtered.sort(key=frequency_key)
        total = len(filtered)
        start = (page - 1) * page_size
        items = [review_word(w, progress.state(w["word"])) for w in filtered[start:start + page_size]]
        return {
            "book": book,
            "level": level,
            "practice_pass": pass_number,
            "sort": sort,
            "q": q,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
            "counts": self.counts(progress),
        }

    def history(self, limit: int = 50) -> dict[str, Any]:
        limit = max(1, min(200, int(limit)))
        sessions = list_sessions(self.data_dir)[:limit]
        return {"items": [session_summary(self.data_dir, s) for s in sessions]}

    def export_notebook(self, query: dict[str, list[str]]) -> tuple[str, str]:
        book = (query.get("book") or ["wrong"])[0]
        level = (query.get("level") or ["all"])[0]
        if book not in {"new", "review", "wrong", "mastered", "all"}:
            raise ApiError(400, "book 参数不正确")
        if level not in self.words.catalog_levels():
            raise ApiError(400, "level 参数不正确")
        progress = self.progress()
        words, pass_number = self.words.notebook_words(level, book, progress, date.today())
        rows = [(word, progress.state(word["word"])) for word in words]
        title = {"new": "词库", "review": "复习本", "wrong": "错题本",
                 "mastered": "已掌握", "all": "全部词"}[book]
        if pass_number is not None:
            title += f" · 第 {pass_number} 遍"
        listening = level in self.words.listening_words
        if listening:
            rows.sort(key=lambda pair: frequency_key(pair[0]))
        columns = "| 单词 | 释义 | 连对 | 错次 |"
        separator = "|---|---|---|---|"
        if listening:
            columns += " 听力词次 | 覆盖套数 |"
            separator += "---|---|"
        lines = [f"# {title}", "", f"共 {len(rows)} 个词。", "", columns, separator]
        for word, state in rows:
            translation = word["translation"].replace("\n", "；").replace("|", "\\|")
            line = f"| {word['word']} | {translation} | {state.streak if state else 0} | {state.wrong_count if state else 0} |"
            if listening:
                line += f" {word['listening_frequency']} | {word['listening_papers']} |"
            lines.append(line)
        return "\n".join(lines) + "\n", f"dictation-{book}.md"

    # ------------------------------------------------------------------
    # mutations
    # ------------------------------------------------------------------
    def reset(self, payload: dict[str, Any]) -> dict[str, Any]:
        scope = str(payload.get("scope") or "")
        if scope == "all":
            with self.lock:
                archived = archive_learning(self.data_dir)
                save_settings(self.data_dir, {"heard_history_since": now_iso()})
            self._mirror("sync_all")
            return {"ok": True, "archived": str(archived) if archived else None}
        if scope == "word":
            word = normalize_word_key(str(payload.get("word") or ""))
            if not word or not self.words.get(word):
                raise ApiError(400, "找不到这个词")
            with self.lock:
                resets = reset_word(self.data_dir, word)
            self._mirror("mirror_resets", resets)
            return {"ok": True, "word": word, "counts": self.counts()}
        raise ApiError(400, "scope 只能是 all 或 word")

    def set_familiar(self, payload: dict[str, Any]) -> dict[str, Any]:
        word = normalize_word_key(str(payload.get("word") or ""))
        marked = payload.get("familiar")
        if not word or not self.words.get(word):
            raise ApiError(400, "找不到这个词")
        if not isinstance(marked, bool):
            raise ApiError(400, "familiar 必须是布尔值")
        with self.lock:
            words = load_familiar_words(self.data_dir)
            if marked:
                words.add(word)
            else:
                words.discard(word)
            settings = save_settings(self.data_dir, {"familiar_words": sorted(words)})
            self._mirror("mirror_settings", settings)
        return {"ok": True, "word": word, "familiar": marked}

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "threshold" not in payload:
            raise ApiError(400, "缺少 threshold")
        try:
            threshold = int(payload["threshold"])
        except (TypeError, ValueError):
            raise ApiError(400, "threshold 必须是数字")
        if not 1 <= threshold <= 20:
            raise ApiError(400, "掌握阈值需在 1–20 之间")
        with self.lock:
            settings = save_settings(self.data_dir, {"threshold": threshold})
            self._mirror("mirror_settings", settings)
        return {"ok": True, "settings": settings, "counts": self.counts()}

    # ------------------------------------------------------------------
    # optional MySQL mirror
    # ------------------------------------------------------------------
    def update_mysql_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            status = self.mysql.save_settings(
                host=payload.get("host"),
                port=payload.get("port"),
                user=payload.get("user"),
                password=payload.get("password"),
                database=payload.get("database"),
                enabled=payload.get("enabled") if "enabled" in payload else None,
            )
        except ValueError as exc:
            raise ApiError(400, str(exc))
        return {"ok": True, "mysql": status}

    def mysql_test(self) -> dict[str, Any]:
        try:
            return self.mysql.test()
        except Exception as exc:  # noqa: BLE001
            self._mirror("record_error", str(exc))
            raise ApiError(502, f"MySQL 连接失败：{exc}")

    def mysql_sync(self) -> dict[str, Any]:
        try:
            return self.mysql.sync_all()
        except Exception as exc:  # noqa: BLE001
            self._mirror("record_error", str(exc))
            raise ApiError(502, f"MySQL 同步失败：{exc}")

    def mysql_restore(self) -> dict[str, Any]:
        try:
            result = self.mysql.restore_all()
        except Exception as exc:  # noqa: BLE001
            self._mirror("record_error", str(exc))
            raise ApiError(502, f"从 MySQL 恢复失败：{exc}")
        self.words.reload_custom()
        return result


class AppProxy:
    def __init__(self, context: "ServerContext"):
        self.context = context

    @property
    def web_dir(self) -> Path:
        return self.context.web_dir

    def __getattr__(self, name: str):
        current = self.context.current_app()
        if current is None:
            raise AttributeError(name)
        return getattr(current, name)


class LocalContext:
    def __init__(self, app: App):
        self.app = app
        self.server_mode = False
        self.web_dir = app.web_dir

    def me(self, token: str | None) -> dict[str, Any]:
        return {"mode": "local", "authenticated": True, "username": "local"}

    def set_user(self, username: str) -> None:
        return None

    def login(self, username: str, password: str):
        return None

    def logout(self, token: str | None) -> None:
        return None


class ServerContext:
    def __init__(self, data_dir: str | Path, web_dir: str | Path, *, shared_ai: bool = False):
        self.data_dir = Path(data_dir).resolve()
        self.web_dir = Path(web_dir).resolve()
        self.server_mode = True
        self.shared_ai = shared_ai
        self.apps: dict[str, App] = {}
        self.tls = threading.local()
        self.app = AppProxy(self)

    def current_app(self) -> App | None:
        user = getattr(self.tls, "username", None)
        return self.app_for(user) if user else None

    def set_user(self, username: str) -> None:
        self.tls.username = username

    def app_for(self, username: str) -> App:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(username or ""))[:64] or "user"
        if safe in self.apps:
            return self.apps[safe]
        user_dir = self.data_dir / "users" / safe
        ensure_dirs(user_dir)
        mysql_config = self.data_dir / "mysql.json"
        user_mysql_config = user_dir / "mysql.json"
        if mysql_config.exists() and not user_mysql_config.exists():
            shutil.copyfile(mysql_config, user_mysql_config)
        app = App(
            user_dir, self.web_dir, owner=username,
            ai_data_dir=self.data_dir if self.shared_ai else None,
            builtin_words=self.data_dir / "words.json",
        )
        self.apps[safe] = app
        return app

    def me(self, token: str | None) -> dict[str, Any]:
        user = mysql.resolve_auth_token(self.data_dir, token or "")
        return {
            "mode": "server",
            "authenticated": bool(user),
            "username": user or "",
        }

    def login(self, username: str, password: str):
        user = mysql.authenticate(self.data_dir, username, password)
        if not user:
            return None
        token = mysql.create_auth_token(self.data_dir, user["username"])
        return user, token

    def logout(self, token: str | None) -> None:
        mysql.delete_auth_token(self.data_dir, token or "")


def _session_token(handler: BaseHTTPRequestHandler) -> str | None:
    cookie = handler.headers.get("Cookie") or ""
    for part in cookie.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "dictation_session" and value:
            return value
    return None


def _cookie_header(token: str | None, max_age: int = 30 * 24 * 3600, secure: bool = False) -> str:
    if not token:
        value = "dictation_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
    else:
        value = (
            f"dictation_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        )
    if secure:
        value += "; Secure"
    return value


def _is_https(handler: BaseHTTPRequestHandler) -> bool:
    return (handler.headers.get("X-Forwarded-Proto") or "").lower() == "https"


def make_handler(app: App, context: Any = None):
    ctx = context or LocalContext(app)
    class Handler(BaseHTTPRequestHandler):
        server_version = f"Dictation/{__version__}"
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._dispatch("PUT")

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        # ------------------------------------------------------------------
        def _dispatch(self, method: str) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            try:
                token = _session_token(self)
                if path == "/api/health" and method == "GET":
                    self._json(200, {"ok": True, "version": __version__})
                    return
                if path == "/api/auth/me" and method == "GET":
                    self._json(200, ctx.me(token))
                    return
                if path == "/api/auth/login" and method == "POST":
                    if not ctx.server_mode:
                        raise ApiError(400, "本地模式不需要登录")
                    body = self._body()
                    result = ctx.login(
                        str(body.get("username") or ""),
                        str(body.get("password") or ""),
                    )
                    if not result:
                        raise ApiError(401, "账号或密码错误，或账号已被禁用")
                    user, auth_token = result
                    self._json(
                        200,
                        {"ok": True, "mode": "server", "username": user["username"]},
                        extra={"Set-Cookie": _cookie_header(auth_token, secure=_is_https(self))},
                    )
                    return
                if path == "/api/auth/logout" and method == "POST":
                    ctx.logout(token)
                    self._json(
                        200,
                        {"ok": True},
                        extra={"Set-Cookie": _cookie_header(None, secure=_is_https(self))},
                    )
                    return
                if path.startswith("/api/"):
                    if ctx.server_mode:
                        me = ctx.me(token)
                        if not me["authenticated"]:
                            raise ApiError(401, "请先登录")
                        ctx.set_user(me["username"])
                    self._api(method, path, query)
                elif method == "GET":
                    self._static(path)
                else:
                    raise ApiError(404, "Not found")
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
            except BrokenPipeError:
                pass
            except ConnectionResetError:
                pass
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._json(500, {"error": f"服务器内部错误：{exc}"})

        def _api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
            if path == "/api/health" and method == "GET":
                self._json(200, {"ok": True, "version": __version__})
                return
            if path == "/api/state" and method == "GET":
                self._json(200, app.state())
                return
            if path == "/api/sessions" and method == "POST":
                self._json(201, app.create_session(self._body()))
                return
            if path == "/api/sessions" and method == "GET":
                try:
                    limit = int((query.get("limit") or ["50"])[0] or 50)
                except ValueError:
                    raise ApiError(400, "limit 参数不正确")
                self._json(200, app.history(limit))
                return
            if path == "/api/books" and method == "GET":
                self._json(200, app.books(query))
                return
            if path == "/api/history" and method == "GET":
                try:
                    limit = int((query.get("limit") or ["50"])[0] or 50)
                except ValueError:
                    raise ApiError(400, "limit 参数不正确")
                self._json(200, app.history(limit))
                return
            if path == "/api/export/notebook" and method == "GET":
                text, filename = app.export_notebook(query)
                self._text(200, text, "text/markdown; charset=utf-8",
                           extra={"Content-Disposition": f'attachment; filename="{filename}"'})
                return
            if path == "/api/words/familiar" and method == "PUT":
                self._json(200, app.set_familiar(self._body()))
                return
            if path == "/api/reset" and method == "POST":
                self._json(200, app.reset(self._body()))
                return
            if path == "/api/settings" and method == "PUT":
                self._json(200, app.update_settings(self._body()))
                return
            if path == "/api/ai/settings" and method == "PUT":
                self._json(200, app.ai_settings(self._body()))
                return
            if path == "/api/ai/test" and method == "POST":
                self._json(200, app.ai_test())
                return
            if path == "/api/mysql/settings" and method == "PUT":
                self._json(200, app.update_mysql_settings(self._body()))
                return
            if path == "/api/mysql/test" and method == "POST":
                self._json(200, app.mysql_test())
                return
            if path == "/api/mysql/sync" and method == "POST":
                self._json(200, app.mysql_sync())
                return
            if path == "/api/mysql/restore" and method == "POST":
                self._json(200, app.mysql_restore())
                return
            if path == "/api/wordbooks/import" and method == "POST":
                self._json(200, app.wordbook_import(self._body()))
                return
            if path == "/api/wordbooks/delete" and method == "POST":
                self._json(200, app.wordbook_delete(self._body()))
                return
            if path == "/api/wordbooks/template" and method == "GET":
                fmt = (query.get("format") or ["json"])[0]
                text, filename, content_type = app.wordbook_template(fmt)
                self._text(200, text, content_type,
                           extra={"Content-Disposition": f'attachment; filename="{filename}"'})
                return

            prefix = "/api/sessions/"
            if path.startswith(prefix):
                rest = path[len(prefix):].strip("/")
                parts = rest.split("/")
                session_id = parts[0]
                if not is_valid_session_id(session_id):
                    raise ApiError(400, "场次 ID 格式不正确")
                sub = parts[1] if len(parts) > 1 else None
                if sub is None and method == "GET":
                    self._json(200, app.session_detail(session_id))
                    return
                if sub == "sheet" and method == "GET":
                    filled = (query.get("filled") or ["0"])[0] in {"1", "true", "yes"}
                    text, filename = app.sheet(session_id, filled=filled)
                    self._text(200, text, "text/markdown; charset=utf-8",
                               extra={"Content-Disposition": f'attachment; filename="{filename}"'})
                    return
                if sub == "report" and method == "GET":
                    self._json(200, app.report(session_id))
                    return
                if sub == "retry-wrong" and method == "POST":
                    self._json(201, app.retry_wrong(session_id, self._body()))
                    return
                if sub == "heard" and method == "POST":
                    self._json(200, app.update_heard(session_id, self._body()))
                    return
                if sub == "answers" and method == "POST":
                    self._json(200, app.save_answers(session_id, self._body()))
                    return
                if sub == "ai-check" and method == "POST":
                    self._json(200, app.ai_check(session_id, self._body()))
                    return
            raise ApiError(404, "接口不存在")

        # ------------------------------------------------------------------
        def _static(self, path: str) -> None:
            if re.fullmatch(r"/pronunciation/(?:us-v1|jenny-v1)/[a-z0-9][a-z0-9'-]{0,63}\.mp3", path):
                clip = app.web_dir / path.lstrip("/")
                if not clip.is_file():
                    raise ApiError(404, "Not found")
                self._bytes(200, clip.read_bytes(), "audio/mpeg", cache_control="public, max-age=604800")
                return
            if path in {"", "/"}:
                file_path = app.web_dir / "index.html"
            else:
                name = path.lstrip("/")
                if "/" in name or "\\" in name or name.startswith("."):
                    raise ApiError(404, "Not found")
                file_path = app.web_dir / name
            if not file_path.is_file():
                raise ApiError(404, "Not found")
            mime, _ = mimetypes.guess_type(str(file_path))
            mime = mime or "application/octet-stream"
            if mime.startswith("text/") or mime in {"application/javascript", "application/json", "image/svg+xml"}:
                mime += "; charset=utf-8"
            self._bytes(200, file_path.read_bytes(), mime)

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > MAX_BODY:
                raise ApiError(413, "请求体太大")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ApiError(400, "请求体不是合法 JSON")
            if not isinstance(data, dict):
                raise ApiError(400, "请求体必须是 JSON 对象")
            return data

        def _json(self, status: int, payload: Any, *, extra: dict[str, str] | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._bytes(status, body, "application/json; charset=utf-8", extra=extra)

        def _text(self, status: int, text: str, content_type: str, *, extra: dict[str, str] | None = None) -> None:
            self._bytes(status, text.encode("utf-8"), content_type, extra=extra)

        def _bytes(
            self, status: int, body: bytes, content_type: str, *,
            extra: dict[str, str] | None = None, cache_control: str = "no-store",
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", cache_control)
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return Handler


def find_port(host: str, start: int, attempts: int = 12) -> int:
    for port in range(start, start + attempts):
        try:
            probe = ThreadingHTTPServer((host, port), BaseHTTPRequestHandler)
        except OSError:
            continue
        else:
            probe.server_close()
            return port
    raise SystemExit(f"端口 {start}–{start + attempts - 1} 都被占用，请用 --port 指定其他端口")


def main() -> int:
    parser = argparse.ArgumentParser(description="单词听写本地服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    parser.add_argument("--web-dir", default=str(APP_ROOT / "web"))
    parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    parser.add_argument("--no-open", action="store_true", help="不要打开浏览器")
    args = parser.parse_args()
    if FROZEN and not args.no_open:
        args.open = True

    data_dir = Path(args.data_dir).resolve()
    web_dir = Path(args.web_dir).resolve()
    ensure_seed_file(data_dir)
    if not (web_dir / "index.html").exists():
        print(f"找不到前端文件：{web_dir / 'index.html'}", file=sys.stderr)
        return 1
    server_config: dict[str, Any] = {}
    try:
        if (data_dir / "server.json").exists():
            server_config = json.loads((data_dir / "server.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        server_config = {}
    server_mode = str(server_config.get("mode") or "").lower() == "server"
    try:
        if server_mode:
            context = ServerContext(data_dir, web_dir, shared_ai=server_config.get("shared_ai") is True)
            handler = make_handler(context.app, context)
        else:
            local_owner = mysql.load_mysql_settings(data_dir).get("owner") or "local"
            app = App(data_dir, web_dir, owner=local_owner)
            context = LocalContext(app)
            handler = make_handler(app, context)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    port = find_port(args.host, args.port)
    server = ThreadingHTTPServer((args.host, port), handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    print(f"听写本 running at {url}")
    if server_mode:
        print("模式: server（需要登录；账号由管理员写入 dictation_users）")
        print("用户数据目录: data/users/<username>")
    else:
        print("模式: local（无需登录）")
    print(f"数据目录: {data_dir}")
    print("Ctrl+C 停止服务")
    if args.open and not args.no_open:
        def opener() -> None:
            time.sleep(0.5)
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=opener, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n停止中…")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
