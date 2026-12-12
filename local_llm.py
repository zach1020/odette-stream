"""Local Ollama discovery and chat helpers for Odette Stream."""
import json
import os
import shutil
import threading
import time
import urllib.request
from pathlib import Path

DEFAULT_MODEL = "qwen3:4b-instruct"
DEFAULT_URLS = ("http://127.0.0.1:11439", "http://127.0.0.1:11434")
MODEL_PREFERENCE = (
    "qwen3:4b-instruct",
    "qwen3:4b",
    "qwen3.5",
    "qwen3",
    "qwen2.5",
    "llama3",
    "gemma",
    "mistral",
)

_LOCK = threading.Lock()
_CACHED_URL = DEFAULT_URLS[0]
_CACHED_MODEL = DEFAULT_MODEL
_CACHED_AT = 0.0
_CACHE_TTL = 60.0


def ensure_local_no_proxy():
    """Ensure local Ollama loopback calls bypass any system HTTP proxy."""
    for key in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(key, "")
        parts = [p.strip() for p in existing.split(",") if p.strip()]
        changed = False
        for host in ("127.0.0.1", "localhost"):
            if host not in parts:
                parts.append(host)
                changed = True
        if changed:
            os.environ[key] = ",".join(parts)


def find_ollama_binary():
    """Locate the Ollama CLI on Apple Silicon / Intel macOS."""
    candidates = [
        shutil.which("ollama"),
        "/opt/homebrew/bin/ollama",
        "/usr/local/bin/ollama",
        "/Applications/Ollama.app/Contents/Resources/ollama",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return Path(path)
    return None


def candidate_urls():
    urls = []
    env_host = os.environ.get("OLLAMA_HOST", "").strip()
    if env_host:
        if not env_host.startswith(("http://", "https://")):
            env_host = "http://" + env_host
        urls.append(env_host.rstrip("/"))
    for url in DEFAULT_URLS:
        if url not in urls:
            urls.append(url)
    return urls


def is_server_ready(url, timeout=0.4):
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/version", timeout=timeout) as res:
            return getattr(res, "status", 200) == 200
    except OSError:
        return False


def any_server_ready(timeout=0.4):
    return any(is_server_ready(url, timeout=timeout) for url in candidate_urls())


def _pick_model(installed, preferred=None):
    names = [m.get("name", "") for m in installed if isinstance(m, dict) and m.get("name")]
    chat_names = [n for n in names if "embed" not in n.casefold()]
    if not chat_names:
        return None
    prefs = ([preferred] if preferred else []) + list(MODEL_PREFERENCE)
    for pref in prefs:
        if not pref:
            continue
        for name in chat_names:
            if name.casefold() == pref.casefold():
                return name
        for name in chat_names:
            if name.casefold().startswith(pref.casefold()):
                return name
    return chat_names[0]


def _discover(preferred_model=None, timeout=1.5):
    for url in candidate_urls():
        try:
            with urllib.request.urlopen(f"{url}/api/tags", timeout=timeout) as r:
                data = json.load(r)
        except (OSError, ValueError, KeyError):
            continue
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            continue
        chosen = _pick_model(models, preferred=preferred_model)
        if chosen:
            return url, chosen
    return None, None


def _post_chat(url, body, timeout):
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def chat_completion(messages, options=None, fmt=None, timeout=18, model=None):
    """Send a chat request to Ollama, auto-discovering port (11439/11434) and installed model on miss."""
    global _CACHED_URL, _CACHED_MODEL, _CACHED_AT
    with _LOCK:
        now = time.monotonic()
        if now - _CACHED_AT > _CACHE_TTL:
            url, chosen = _CACHED_URL, model or _CACHED_MODEL
        else:
            url, chosen = _CACHED_URL, model or _CACHED_MODEL

    body = {"model": chosen, "stream": False, "messages": messages}
    if options:
        body["options"] = options
    if fmt:
        body["format"] = fmt

    try:
        return _post_chat(url, body, timeout)
    except (OSError, ValueError, KeyError):
        found_url, found_model = _discover(preferred_model=model or DEFAULT_MODEL)
        if not found_url or not found_model:
            raise
        with _LOCK:
            _CACHED_URL = found_url
            _CACHED_MODEL = found_model
            _CACHED_AT = time.monotonic()
        if found_url == url and found_model == chosen:
            raise
        body["model"] = found_model
        return _post_chat(found_url, body, timeout)
