"""Persistent knowledge base: this is how FORGE 'learns'.

Every lesson, user preference, design decision and piece of feedback is stored
in data/knowledge.json. The agent can search it (recall), add to it (remember),
and the most important entries are loaded into the system prompt at the start
of every new conversation.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
KB_FILE = DATA_DIR / "knowledge.json"
CONV_DIR = DATA_DIR / "conversations"

_lock = threading.Lock()

CATEGORIES = ["preference", "lesson", "design", "part", "feedback", "fact"]


def _load() -> list[dict]:
    if not KB_FILE.exists():
        return []
    try:
        return json.loads(KB_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def _save(items: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = KB_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(KB_FILE)


def remember(content: str, category: str = "lesson", tags: list[str] | None = None,
             importance: int = 3) -> dict:
    category = category if category in CATEGORIES else "lesson"
    importance = max(1, min(5, int(importance)))
    entry = {
        "id": uuid.uuid4().hex[:10],
        "content": content.strip(),
        "category": category,
        "tags": [t.lower().strip() for t in (tags or []) if t.strip()],
        "importance": importance,
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "uses": 0,
    }
    with _lock:
        items = _load()
        items.append(entry)
        _save(items)
    return entry


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 2}


def recall(query: str, limit: int = 8) -> list[dict]:
    q = _tokens(query)
    with _lock:
        items = _load()
        scored = []
        for it in items:
            words = _tokens(it["content"]) | set(it["tags"]) | {it["category"]}
            overlap = len(q & words)
            if overlap == 0 and q:
                continue
            score = overlap * 2 + it["importance"] * 0.5 + min(it["uses"], 10) * 0.1
            scored.append((score, it))
        scored.sort(key=lambda s: s[0], reverse=True)
        hits = [it for _, it in scored[:limit]]
        ids = {h["id"] for h in hits}
        for it in items:
            if it["id"] in ids:
                it["uses"] += 1
        if hits:
            _save(items)
    return hits


def forget(entry_id: str) -> bool:
    with _lock:
        items = _load()
        kept = [i for i in items if i["id"] != entry_id]
        if len(kept) == len(items):
            return False
        _save(kept)
    return True


def all_items() -> list[dict]:
    with _lock:
        return _load()


def core_memory(limit: int = 25) -> str:
    """Highest-value memories, rendered for the system prompt."""
    items = sorted(all_items(), key=lambda i: (i["importance"], i["uses"]), reverse=True)[:limit]
    if not items:
        return "(empty - you have not learned anything yet. Start learning.)"
    return "\n".join(f"- [{i['category']}] {i['content']}" for i in items)


# ---------------------------------------------------------------- conversations

def save_conversation(conv_id: str, title: str, messages: list, transcript: list,
                      core: str, provider: str = "claude") -> None:
    CONV_DIR.mkdir(parents=True, exist_ok=True)
    (CONV_DIR / f"{conv_id}.json").write_text(
        json.dumps({"id": conv_id, "title": title, "updated": time.time(), "provider": provider,
                    "core_memory": core, "messages": messages, "transcript": transcript},
                   ensure_ascii=False), encoding="utf-8")


def load_conversation(conv_id: str) -> dict | None:
    if not re.fullmatch(r"[a-f0-9]{8,32}", conv_id):
        return None
    f = CONV_DIR / f"{conv_id}.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def list_conversations() -> list[dict]:
    if not CONV_DIR.exists():
        return []
    out = []
    for f in CONV_DIR.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append({"id": d["id"], "title": d["title"], "updated": d["updated"],
                        "provider": d.get("provider", "claude")})
        except (json.JSONDecodeError, KeyError):
            continue
    return sorted(out, key=lambda c: c["updated"], reverse=True)


def delete_conversation(conv_id: str) -> bool:
    if not re.fullmatch(r"[a-f0-9]{8,32}", conv_id):
        return False
    f = CONV_DIR / f"{conv_id}.json"
    if f.exists():
        f.unlink()
        return True
    return False
