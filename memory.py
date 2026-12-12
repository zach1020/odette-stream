"""Consent-gated viewer memory for Twitch chat conversations."""
from datetime import datetime, timezone
import re
import threading

MAX_NOTES = 12
MAX_HISTORY = 12
MAX_NOTE_LEN = 180
MAX_TURN_LEN = 260

_OPT_IN_RE = re.compile(
    r"^(?:(?:yes|yeah|yep|sure|okay|ok|please)[,\s]+)*"
    r"(?:you\s+(?:can|may)\s+remember\s+me|remember\s+(?:me|who\s+i\s+am)|"
    r"opt[\s-]?in(?:\s+to\s+memory)?|(?:i\s+(?:give\s+)?consent|you\s+have\s+my\s+consent)"
    r"(?:\s+to\s+(?:remember(?:ing)?\s+me|save\s+my\s+chats?))?|"
    r"save\s+my\s+chats?)\b"
    r"(?:[\s,.;:!-]+(?:(?:and\s+)?(?:remember\s+)?(?:that\s+)?(.+)))?$",
    re.I,
)

_OPT_OUT_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"forget\s+(?:me|everything(?:\s+about\s+me)?|my\s+(?:chats?|messages?|info|data|memory))|"
    r"(?:delete|erase|clear|wipe|remove)\s+my\s+(?:memory|memories|chats?|data|history)|"
    r"stop\s+remembering\s+me|"
    r"don['’]?t\s+remember\s+me|do\s+not\s+remember\s+me|"
    r"opt[\s-]?out(?:\s+of\s+memory)?|revoke\s+(?:my\s+)?consent"
    r")[\s.!?]*$",
    re.I,
)

_INSPECT_RE = re.compile(
    r"^(?:what\s+do\s+you\s+(?:remember|know)\s+about\s+me|"
    r"do\s+you\s+remember\s+(?:me|anything\s+about\s+me|who\s+i\s+am)|"
    r"show\s+my\s+memory|who\s+am\s+i)[\s.!?]*$",
    re.I,
)

_REMEMBER_NOTE_RE = re.compile(
    r"^(?:please\s+)?remember\s+(?:that\s+|about\s+me\s+(?:that\s+)?|this\s*[:,-]?\s*)?(?!for\s+tonight\b)(.+)$",
    re.I,
)


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def viewer_key(name, user_id=None):
    if user_id is not None and str(user_id).strip():
        return "twitch:" + str(user_id).strip()
    clean = (name or "").strip().casefold()
    return "name:" + clean if clean else ""


def parse_memory_intent(prompt):
    """Classify explicit consent / memory requests in a viewer prompt.

    Returns (action, payload) where action is one of:
    'opt_in', 'opt_out', 'inspect', 'note', or None.
    """
    text = (prompt or "").strip()
    if not text:
        return None, ""
    if _OPT_OUT_RE.fullmatch(text):
        return "opt_out", ""
    m = _OPT_IN_RE.fullmatch(text)
    if m:
        extra = (m.group(1) or "").strip(" ,.!?")
        return "opt_in", extra[:MAX_NOTE_LEN]
    if _INSPECT_RE.fullmatch(text):
        return "inspect", ""
    m = _REMEMBER_NOTE_RE.fullmatch(text)
    if m:
        note = m.group(1).strip(" ,.!?")
        if note:
            return "note", note[:MAX_NOTE_LEN]
    return None, ""


class ViewerMemory:
    """Stores per-viewer identity, notes, and recent chat history ONLY with explicit consent."""

    def __init__(self, path, read_fn, save_fn, vault=None):
        self.path = path
        self._read = read_fn
        self._save = save_fn
        self.vault = vault
        self.lock = threading.RLock()
        raw = self._read(path, {})
        viewers = raw.get("viewers") if isinstance(raw, dict) else None
        self._viewers = viewers if isinstance(viewers, dict) else {}

    def _persist(self):
        self._save(self.path, {"version": 1, "viewers": self._viewers})

    def _find_key(self, name, user_id=None):
        primary = viewer_key(name, user_id)
        if primary in self._viewers:
            return primary
        # If a user previously consented by name (e.g. legacy/rehearsal) and now has a Twitch ID, migrate.
        if user_id is not None and str(user_id).strip() and name:
            fallback = viewer_key(name, None)
            if fallback in self._viewers:
                return fallback
        return primary

    def has_consent(self, name, user_id=None):
        with self.lock:
            key = self._find_key(name, user_id)
            rec = self._viewers.get(key)
            return bool(rec and rec.get("consented"))

    def grant_consent(self, name, user_id=None, note=""):
        with self.lock:
            key = viewer_key(name, user_id)
            old_key = self._find_key(name, user_id)
            now = _now_iso()
            rec = self._viewers.pop(old_key, None) if old_key != key else self._viewers.get(key)
            if not isinstance(rec, dict):
                rec = {
                    "user_id": str(user_id).strip() if user_id is not None else "",
                    "display_name": name.strip() or "Viewer",
                    "consented": True,
                    "consented_at": now,
                    "updated_at": now,
                    "notes": [],
                    "history": [],
                }
            else:
                rec["consented"] = True
                rec["display_name"] = name.strip() or rec.get("display_name", "Viewer")
                if user_id is not None and str(user_id).strip():
                    rec["user_id"] = str(user_id).strip()
                rec.setdefault("consented_at", now)
                rec["updated_at"] = now
                rec.setdefault("notes", [])
                rec.setdefault("history", [])
            if note:
                self._append_note(rec, note)
            self._viewers[key] = rec
            self._persist()
            if self.vault is not None:
                self.vault.sync_viewer(rec)
            return dict(rec)

    def revoke_consent(self, name, user_id=None):
        with self.lock:
            removed = False
            names_to_delete = {name} if name else set()
            for k in {viewer_key(name, user_id), viewer_key(name, None)}:
                if k and k in self._viewers:
                    rec = self._viewers.pop(k)
                    if isinstance(rec, dict) and rec.get("display_name"):
                        names_to_delete.add(rec["display_name"])
                    removed = True
            if removed:
                self._persist()
                if self.vault is not None:
                    for n in names_to_delete:
                        self.vault.delete_viewer(n)
            return removed

    def _append_note(self, rec, note):
        clean = " ".join(note.split())[:MAX_NOTE_LEN]
        if not clean:
            return
        notes = rec.setdefault("notes", [])
        if any(existing.casefold() == clean.casefold() for existing in notes):
            return
        notes.append(clean)
        if len(notes) > MAX_NOTES:
            del notes[:-MAX_NOTES]

    def add_note(self, name, note, user_id=None):
        with self.lock:
            key = self._find_key(name, user_id)
            rec = self._viewers.get(key)
            if not rec or not rec.get("consented"):
                return False
            rec["display_name"] = name.strip() or rec.get("display_name", "Viewer")
            rec["updated_at"] = _now_iso()
            self._append_note(rec, note)
            self._persist()
            if self.vault is not None:
                self.vault.sync_viewer(rec)
            return True

    def record_turn(self, name, user_text, odette_text, user_id=None):
        with self.lock:
            key = self._find_key(name, user_id)
            rec = self._viewers.get(key)
            if not rec or not rec.get("consented"):
                return False
            rec["display_name"] = name.strip() or rec.get("display_name", "Viewer")
            now = _now_iso()
            rec["updated_at"] = now
            history = rec.setdefault("history", [])
            history.append({
                "user": " ".join((user_text or "").split())[:MAX_TURN_LEN],
                "odette": " ".join((odette_text or "").split())[:MAX_TURN_LEN],
                "at": now,
            })
            if len(history) > MAX_HISTORY:
                del history[:-MAX_HISTORY]
            self._persist()
            if self.vault is not None:
                self.vault.sync_viewer(rec)
            return True

    def get_context(self, name, user_id=None):
        """Return a safe read-only snapshot for prompt building, or None if not consented."""
        with self.lock:
            key = self._find_key(name, user_id)
            rec = self._viewers.get(key)
            if not rec or not rec.get("consented"):
                return None
            return {
                "name": name.strip() or rec.get("display_name", "Viewer"),
                "consented": True,
                "notes": list(rec.get("notes", [])),
                "history": [dict(turn) for turn in rec.get("history", [])],
            }

    def describe(self, name, user_id=None):
        ctx = self.get_context(name, user_id)
        if not ctx:
            return None
        notes = ctx["notes"]
        turns = len(ctx["history"])
        parts = [f"I remember you, {ctx['name']}!"]
        if notes:
            parts.append("Saved notes: " + "; ".join(notes[-4:]) + ".")
        if turns:
            parts.append(f"I also remember our last {turns} chat{'s' if turns != 1 else ''}.")
        elif not notes:
            parts.append("You've opted in, so I'll remember our chats as we talk.")
        parts.append("Say !forgetme anytime to erase your memory.")
        return " ".join(parts)

    def consented_viewers(self):
        with self.lock:
            rows = []
            for rec in self._viewers.values():
                if rec.get("consented"):
                    rows.append({
                        "name": rec.get("display_name", "Viewer"),
                        "notes": len(rec.get("notes", [])),
                        "turns": len(rec.get("history", [])),
                    })
            rows.sort(key=lambda r: r["name"].casefold())
            return rows

    def clear_all(self):
        with self.lock:
            self._viewers.clear()
            self._persist()
            if self.vault is not None:
                self.vault.clear_viewers()
