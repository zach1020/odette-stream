import os
import sys
import subprocess
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata, collect_dynamic_libs
base = Path(SPECPATH)
commit = subprocess.check_output(["git", "-C", str(base), "rev-parse", "HEAD"], text=True).strip()
voices = base / "models"
notices = base / "build" / "odette-notices"
subprocess.run([sys.executable, str(base/"scripts/third_party_notices.py"), str(notices)], check=True)
snapshot = Path(os.getenv("ODETTE_WHISPER", voices / "whisper"))
kokoro_model = "kokoro-v1.0.onnx" if (voices / "kokoro-v1.0.onnx").is_file() else "kokoro-v1.0.int8.onnx"
datas = [(str(base/"Odette.png"),"."), (str(base/"notices"),"notices"), (str(notices),"notices/packages")] + [(str(voices / n),"models") for n in (kokoro_model,"voices-v1.0.bin")]
if (base / "fonts").is_dir():
    datas += [(str(f), "fonts") for f in sorted((base / "fonts").glob("*.ttf"))]
# Cache snapshot entries are symlinks; preserve their public model filenames.
datas += [(str(snapshot / n),"models/whisper") for n in ("config.json","model.bin","vocabulary.txt","tokenizer.json")]
for pkg in ("kokoro_onnx","espeakng_loader","phonemizer","language_tags","faster_whisper","emoji"):
    datas += collect_data_files(pkg)
for dist in ("kokoro-onnx","phonemizer","faster-whisper","ctranslate2","huggingface-hub","tqdm","filelock","pyyaml","packaging","onnxruntime","dlinfo","sounddevice"):
    datas += copy_metadata(dist)
a=Analysis([str(base/"app.py")],pathex=[str(base)],binaries=[(str(base/name),".") for name in ("odette-hotkey", "odette-install")] + collect_dynamic_libs("espeakng_loader") + collect_dynamic_libs("_sounddevice_data") + collect_dynamic_libs("ctranslate2"),datas=datas,
    hiddenimports=["phonemizer.backend.espeak","phonemizer.backend.espeak.wrapper"],excludes=["torch","PyQt5","scipy","matplotlib","pytest","IPython"])
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="Odette Stream",console=False,argv_emulation=False)
coll=COLLECT(exe,a.binaries,a.datas,name="Odette Stream")
app=BUNDLE(coll,icon=str(base/"Odette.icns"),name="Odette Stream.app",bundle_identifier="studio.odette.stream",
    info_plist={"CFBundleDisplayName":"Odette Stream","CFBundleShortVersionString":"0.2.0","OdetteBuildCommit":commit,"NSMicrophoneUsageDescription":"Odette listens locally for her name so you can run your stream hands-free."})
