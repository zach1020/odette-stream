"""Obsidian vault sync & recall for Odette Vault."""
from datetime import datetime, timezone
from pathlib import Path
import re
import threading

DEFAULT_VAULT = Path.home() / "Documents" / "Odette Vault"

HOME_TEMPLATE = """---
type: dashboard
updated: {date}
tags:
  - odette
  - moc
---

# Odette Vault

Welcome to **Odette's** Obsidian vault. Odette keeps her persona, stream session notes, consented Twitch viewer memories, and daily activity logs here.

## Sections
- [[Identity|Odette's Identity & Rules]]
- **Sessions/** — Daily stream notes, queued viewer questions, and saved replays
- **Viewers/** — Consent-gated Twitch viewer notes & chat history (erased immediately on `!forgetme`)
- **Notes/** — Permanent notes saved by the streamer (`"Odette, save to your vault ..."`)
- **Logs/** — Daily voice & Twitch chat activity logs
"""

IDENTITY_TEMPLATE = """---
type: identity
updated: {date}
tags:
  - odette
  - persona
---

# Odette

I am **Odette**, an always-on local AI stream companion and voice assistant.

## Core Principles
- **Listen smartly:** Respond when addressed directly, and stay quiet when the streamer is talking *about* me.
- **Consent first:** Never store Twitch viewer identities, notes, or chat history without explicit permission (`!rememberme` / `@Odette remember me`). Erase everything immediately on `!forgetme` / `@Odette forget me`.
- **Stay local & helpful:** Use local speech, local LLMs, OBS controls, and this Obsidian vault to keep streams smooth and fun.
"""


def _safe_filename(name):
    cleaned = re.sub(r'[\\/:*?"<>|#^\[\]]+', "", (name or "").strip())
    cleaned = " ".join(cleaned.split())[:80]
    return cleaned or "Viewer"


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _now_hm():
    return datetime.now().strftime("%H:%M")


class OdetteVault:
    """Manages Odette's Obsidian vault (sessions, consented viewers, notes, logs)."""

    def __init__(self, path):
        self.root = Path(path)
        self.lock = threading.RLock()
        self.ensure_structure()

    def ensure_structure(self):
        with self.lock:
            for sub in ("Sessions", "Viewers", "Notes", "Logs", ".obsidian"):
                (self.root / sub).mkdir(parents=True, exist_ok=True)
            today = _today()
            home = self.root / "Home.md"
            if not home.exists():
                home.write_text(HOME_TEMPLATE.format(date=today), encoding="utf-8")
            identity = self.root / "Identity.md"
            if not identity.exists():
                identity.write_text(IDENTITY_TEMPLATE.format(date=today), encoding="utf-8")
            app_cfg = self.root / ".obsidian" / "app.json"
            if not app_cfg.exists():
                app_cfg.write_text('{"alwaysUpdateLinks": true, "newFileLocation": "folder", "newFileFolderPath": "Notes"}\n', encoding="utf-8")

    def sync_viewer(self, record):
        """Write or update a consented viewer's markdown note. Never writes unconsented records."""
        if not record or not record.get("consented"):
            return None
        with self.lock:
            self.ensure_structure()
            name = record.get("display_name") or "Viewer"
            path = self.root / "Viewers" / f"{_safe_filename(name)}.md"
            notes = record.get("notes", [])
            history = record.get("history", [])
            lines = [
                "---",
                "type: viewer",
                f'name: "{name.replace(chr(34), chr(39))}"',
                f'twitch_id: "{record.get("user_id", "")}"',
                "consented: true",
                f'consented_at: "{record.get("consented_at", "")}"',
                f'updated_at: "{record.get("updated_at", "")}"',
                "tags:",
                "  - odette/viewer",
                "  - consented",
                "---",
                "",
                f"# {name}",
                "",
                "Back to [[Home|Odette Vault]].",
                "",
                "## Remembered Notes",
            ]
            if notes:
                lines.extend(f"- {n}" for n in notes)
            else:
                lines.append("- *(No explicit notes saved yet.)*")
            lines.extend(["", "## Recent Conversations"])
            if history:
                for turn in history[-12:]:
                    ts = turn.get("at", "")
                    user_msg = turn.get("user", "")
                    odette_msg = turn.get("odette", "")
                    lines.append(f"- **{ts}** — **{name}:** {user_msg}")
                    if odette_msg:
                        lines.append(f"  - **Odette:** {odette_msg}")
            else:
                lines.append("- *(Opted in; waiting for our next chat.)*")
            lines.append("")
            path.write_text("\n".join(lines), encoding="utf-8")
            return path

    def delete_viewer(self, name):
        """Immediately delete a viewer's markdown file when consent is revoked."""
        with self.lock:
            path = self.root / "Viewers" / f"{_safe_filename(name)}.md"
            if path.exists():
                path.unlink()
                return True
            return False

    def clear_viewers(self):
        with self.lock:
            vdir = self.root / "Viewers"
            if vdir.is_dir():
                for p in vdir.glob("*.md"):
                    p.unlink(missing_ok=True)

    def append_session(self, heading, text):
        with self.lock:
            self.ensure_structure()
            day = _today()
            path = self.root / "Sessions" / f"{day}.md"
            if not path.exists():
                header = (
                    f"---\ntype: session\ndate: {day}\ntags:\n  - odette/session\n---\n\n"
                    f"# Stream Session · {day}\n\nBack to [[Home|Odette Vault]].\n\n"
                )
                path.write_text(header, encoding="utf-8")
            with path.open("a", encoding="utf-8") as f:
                f.write(f"- **[{_now_hm()}] {heading}:** {text.strip()}\n")
            return path

    def append_log(self, kind, text):
        clean = " ".join((text or "").split())
        if not clean:
            return None
        with self.lock:
            self.ensure_structure()
            day = _today()
            path = self.root / "Logs" / f"{day}.md"
            if not path.exists():
                header = (
                    f"---\ntype: log\ndate: {day}\ntags:\n  - odette/log\n---\n\n"
                    f"# Activity Log · {day}\n\nBack to [[Home|Odette Vault]].\n\n"
                )
                path.write_text(header, encoding="utf-8")
            with path.open("a", encoding="utf-8") as f:
                f.write(f"- **{_now_hm()}** `{kind}` — {clean}\n")
            return path

    def save_note(self, text, title=None):
        clean = " ".join((text or "").split())
        if not clean:
            return None
        with self.lock:
            self.ensure_structure()
            day = _today()
            if title:
                fname = _safe_filename(title) + ".md"
            else:
                fname = f"Vault Notes.md"
            path = self.root / "Notes" / fname
            if not path.exists():
                note_title = title or "Vault Notes"
                header = (
                    f"---\ntype: note\ncreated: {day}\nupdated: {day}\ntags:\n  - odette/note\n---\n\n"
                    f"# {note_title}\n\nBack to [[Home|Odette Vault]].\n\n"
                )
                path.write_text(header, encoding="utf-8")
            with path.open("a", encoding="utf-8") as f:
                f.write(f"- **[{day} {_now_hm()}]** {clean}\n")
            return path

    def search_notes(self, query, limit=4):
        """Find relevant snippets from Odette's Notes, Sessions, and Identity (never leaking viewer notes to other viewers)."""
        stop = set("the a an is are for what who how do does you your this that i in of at we he she they my me about odette vault note notes".split())
        terms = set(re.findall(r"[a-z0-9]+", (query or "").casefold())) - stop
        if not terms:
            return []
        matches = []
        with self.lock:
            candidates = []
            for folder in ("Notes", "Sessions"):
                d = self.root / folder
                if d.is_dir():
                    candidates.extend(sorted(d.glob("*.md"), reverse=True)[:15])
            ident = self.root / "Identity.md"
            if ident.is_file():
                candidates.append(ident)
            for path in candidates:
                try:
                    raw = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                for line in raw.splitlines():
                    s = line.strip()
                    if not s or s.startswith(("---", "type:", "date:", "created:", "updated:", "tags:", "Back to [[")):
                        continue
                    s_clean = re.sub(r"^\-\s*(?:\*\*\[[^\]]+\]\*\*\s*)?", "", s).strip("#* ")
                    line_words = set(re.findall(r"[a-z0-9]+", s_clean.casefold())) - stop
                    score = len(terms & line_words)
                    if score:
                        matches.append((score, path.stem, s_clean[:240]))
        matches.sort(key=lambda item: item[0], reverse=True)
        return [f"{stem}: {snippet}" for _, stem, snippet in matches[:limit]]
