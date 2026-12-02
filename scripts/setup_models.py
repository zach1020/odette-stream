"""Fetch the models used by Odette. Run with --chat for conversational replies and search."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
WHISPER = "https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120"
FILES = [
    (KOKORO, "kokoro-v1.0.int8.onnx", "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
    (KOKORO, "voices-v1.0.bin", "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    (WHISPER, "whisper/config.json", "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
    (WHISPER, "whisper/model.bin", "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
    (WHISPER, "whisper/tokenizer.json", "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
    (WHISPER, "whisper/vocabulary.txt", "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(base, name, expected):
    path = ROOT / "models" / name
    if path.is_file() and digest(path) == expected:
        print(f"Verified {name}", flush=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        part = Path(tmp.name)
    try:
        print(f"Downloading {name}", flush=True)
        url = f"{base}/{path.name}"
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--retry", "3", "--connect-timeout", "15", "--output", str(part), url], check=True)
        if digest(part) != expected:
            raise ValueError(f"Checksum mismatch for {name}")
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def setup_chat():
    cli = shutil.which("ollama") or "/opt/homebrew/bin/ollama"
    if not Path(cli).is_file():
        raise SystemExit("Install Ollama first (brew install ollama), then rerun with --chat.")
    env = {**os.environ, "OLLAMA_HOST":"127.0.0.1:11439"}
    def ready():
        try:
            with urlopen("http://127.0.0.1:11439/api/version", timeout=1) as response:
                return response.status == 200
        except OSError:
            return False
    server = None
    try:
        if not ready():
            server = subprocess.Popen([cli,"serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(50):
                if ready():
                    break
                time.sleep(.2)
            else:
                raise SystemExit("Could not start Ollama on port 11439.")
        subprocess.run([cli, "pull", "qwen3:4b-instruct"], env=env, check=True)
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            server.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chat", action="store_true", help="also pull the Qwen model with Ollama")
    args = parser.parse_args()
    for entry in FILES:
        fetch(*entry)
    if args.chat:
        setup_chat()
