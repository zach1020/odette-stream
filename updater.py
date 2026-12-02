"""Find and stage a private, commit-specific GitHub build for the Mac app."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from tempfile import TemporaryDirectory

REPO = "zach1020/odette-stream"
ASSET = "Odette-Stream-arm64.zip"
APP = "Odette Stream.app"
BUNDLE_ID = "studio.odette.stream"


class UpdateError(Exception):
    """A message suitable for display on a shared screen."""


@dataclass(frozen=True)
class Release:
    commit: str
    asset_id: int
    size: int
    digest: str


def installed_app():
    binary = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False) and binary.parent.name == "MacOS":
        return binary.parents[2]
    raise UpdateError("Open the installed Mac app to check for updates.")


def metadata(bundle):
    with (bundle / "Contents/Info.plist").open("rb") as info:
        return plistlib.load(info)


def environment():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("_PYI_", "DYLD_")) and k not in {"PYTHONHOME", "PYTHONPATH", "GH_DEBUG"}}
    env.update(GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", PYINSTALLER_RESET_ENVIRONMENT="1")
    return env


def api(endpoint, output=None, allow_missing=False):
    cli = shutil.which("gh", path="/opt/homebrew/bin:/usr/local/bin:" + os.defpath)
    if not cli:
        raise UpdateError("Install GitHub CLI and run gh auth login on this Mac to access private updates.")
    args = [cli, "api", "--hostname", "github.com"]
    if output is not None:
        args += ["-H", "Accept: application/octet-stream"]
    try:
        result = subprocess.run([*args, f"repos/{REPO}/{endpoint}"], env=environment(),
                                stdin=subprocess.DEVNULL, stdout=output or subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=900 if output else 30)
    except (OSError, subprocess.TimeoutExpired):
        raise UpdateError("GitHub could not be reached. Check your connection and try again.") from None
    if result.returncode:
        if allow_missing and b"HTTP 404" in result.stderr:
            return None
        raise UpdateError("GitHub request failed. Check your connection and that gh auth login has access to the private Odette repository.")
    if output is None:
        return json.loads(result.stdout)


def check(bundle):
    current = metadata(bundle).get("OdetteBuildCommit")
    commit = api("commits/main")["sha"]
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise UpdateError("GitHub returned an unrecognized build identifier.")
    if commit == current:
        return None
    tag = "build-" + commit
    release = api("releases/tags/" + tag, allow_missing=True)
    if release is None:
        raise UpdateError(f"No published build for {commit[:8]} yet. Check the build in GitHub Actions and try again.")
    if release.get("draft") or release["tag_name"] != tag:
        raise UpdateError("This build has not been published yet.")
    for asset in release["assets"]:
        if asset["name"] == ASSET and asset["state"] == "uploaded" and asset["size"] > 0:
            digest = asset.get("digest") or ""
            if re.fullmatch("sha256:[a-f0-9]{64}", digest):
                return Release(commit, asset["id"], asset["size"], digest[7:])
    raise UpdateError("The build has no verified Apple Silicon download yet. Try again after publication.")


def prepare(bundle, release):
    try:
        folder = TemporaryDirectory(prefix=".odette-update-", dir=bundle.parent)
    except OSError:
        raise UpdateError("Move Odette to your Applications folder in your home directory and try again.") from None
    try:
        root = Path(folder.name)
        archive = root / ASSET
        with archive.open("wb") as output:
            api(f"releases/assets/{release.asset_id}", output)
        with archive.open("rb") as stream:
            if archive.stat().st_size != release.size or hashlib.file_digest(stream, "sha256").hexdigest() != release.digest:
                raise UpdateError("The download failed its integrity check. Download it again.")
        subprocess.run(["/usr/bin/ditto", "-x", "-k", archive, root], check=True, capture_output=True)
        archive.unlink()
        candidate = root / APP
        info = metadata(candidate)
        if info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("OdetteBuildCommit") != release.commit:
            raise UpdateError("The downloaded app does not match the requested Odette build.")
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", candidate], check=True, capture_output=True)
        subprocess.run(["/usr/bin/lipo", "-verify_arch", "arm64", candidate / "Contents/MacOS/Odette Stream"],
                       check=True, capture_output=True)
        return folder
    except BaseException:
        folder.cleanup()
        raise


def restart(bundle, folder):
    # Move the stage out of TemporaryDirectory's ownership before starting the helper.
    # It keeps the old app until Launch Services accepts the replacement.
    stage = Path(folder.name)
    handoff = stage.with_name(stage.name + "-install")
    stage.rename(handoff)
    try:
        helper = bundle / "Contents/Frameworks/odette-install"
        subprocess.Popen([helper, str(os.getpid()), bundle, handoff], start_new_session=True,
                         env=environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        handoff.rename(stage)
        raise
    folder.cleanup()
