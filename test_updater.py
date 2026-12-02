import hashlib
from pathlib import Path
import plistlib
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import updater

OLD = "a" * 40
NEW = "b" * 40


class Updates(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / updater.APP
        self.bundle(self.app, OLD)

    def bundle(self, path, commit):
        (path / "Contents").mkdir(parents=True)
        (path / "Contents/Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleIdentifier": updater.BUNDLE_ID, "OdetteBuildCommit": commit}))

    def test_current_and_unpublished(self):
        asset = dict(id=34, size=42, name=updater.ASSET, state="uploaded", digest="sha256:" + "c" * 64)
        with patch("updater.api", return_value=dict(tag_name="build-" + OLD, assets=[asset])) as api:
            self.assertIsNone(updater.check(self.app))
            api.assert_called_once_with("releases/latest", allow_missing=True)
        with patch("updater.api", return_value=None), self.assertRaisesRegex(updater.UpdateError, "published"):
            updater.check(self.app)

    def test_unknown_tags_drafts_and_prereleases_are_rejected(self):
        for release in (dict(tag_name="v1"), dict(tag_name="build-" + NEW, draft=True),
                        dict(tag_name="build-" + NEW, prerelease=True)):
            with self.subTest(release=release), patch("updater.api", return_value=release):
                with self.assertRaises(updater.UpdateError):
                    updater.check(self.app)

    def test_published_asset_must_have_github_digest(self):
        asset = dict(id=34, size=42, name=updater.ASSET, state="uploaded", digest=None)
        release = dict(tag_name="build-" + NEW, assets=[asset])
        with patch("updater.api", return_value=release), self.assertRaises(updater.UpdateError):
            updater.check(self.app)
        asset["digest"] = "sha256:" + "c" * 64
        with patch("updater.api", return_value=release):
            self.assertEqual(updater.check(self.app), updater.Release(NEW, 34, 42, "c" * 64))

    def test_corrupt_or_wrong_bundle_leaves_installed_copy_usable(self):
        payload = b"staged data"
        digest = hashlib.sha256(payload).hexdigest()
        def download(_, output):
            output.write(payload)
        def extract(args, **kwargs):
            self.bundle(args[-1] / updater.APP, OLD)
        for expected, reason in [("0" * 64, "integrity"), (digest, "match")]:
            with patch("updater.api", side_effect=download), patch("updater.subprocess.run", side_effect=extract), self.assertRaisesRegex(updater.UpdateError, reason):
                updater.prepare(self.app, updater.Release(NEW, 34, len(payload), expected))
            self.assertEqual(list(self.app.parent.iterdir()), [self.app])
            self.assertEqual(updater.metadata(self.app)["OdetteBuildCommit"], OLD)

    def test_failed_signature_cleans_stage(self):
        def command(args, **kwargs):
            if args[0].endswith("/ditto"):
                self.bundle(args[-1] / updater.APP, NEW)
            else:
                raise subprocess.CalledProcessError(1, args)
        with patch("updater.api", side_effect=lambda _, out: out.write(b"x")), patch("updater.subprocess.run", side_effect=command), self.assertRaises(subprocess.CalledProcessError):
            updater.prepare(self.app, updater.Release(NEW, 34, 1, hashlib.sha256(b"x").hexdigest()))
        self.assertEqual(list(self.app.parent.iterdir()), [self.app])
