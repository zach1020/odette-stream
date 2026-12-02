"""Render formatted channel or model text as a single plain-text reply."""
import re

from markdown_it import MarkdownIt

# Twitch handles can begin or end with an underscore.
_HANDLE = re.compile(r"@[A-Za-z0-9_]+")


def _handle(state, silent):
    match = _HANDLE.match(state.src, state.pos, state.posMax)
    if not match:
        return False
    if not silent:
        state.append_pending(match[0])
    state.pos = match.end()
    return True


_PARSER = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable(["table", "strikethrough"])
_PARSER.inline.ruler.enable("linkify")
_PARSER.inline.ruler.before("emphasis", "twitch_handle", _handle)


def _inline(tokens):
    parts = []
    href, label_start = "", 0
    for token in tokens:
        if token.type == "link_open":
            href = token.attrGet("href") or ""
            label_start = len(parts)
        elif token.type == "link_close":
            label = "".join(parts[label_start:])
            if token.info != "auto" and href.startswith(("https://", "http://")) and href != label:
                parts.append(f" ({href})" if label else href)
        elif token.type == "image":
            parts.append(_inline(token.children or []))
        elif token.type in ("text", "code_inline"):
            parts.append(token.content)
        elif token.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return "".join(parts)


def plain_reply(text):
    blocks = []
    for token in _PARSER.parse(text):
        if token.type == "inline":
            blocks.append(_inline(token.children or []))
        elif token.type in ("fence", "code_block"):
            blocks.append(token.content)
    return " ".join(" ".join(blocks).split())
