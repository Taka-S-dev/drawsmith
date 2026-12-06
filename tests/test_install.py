import hashlib
import io
import os
import shutil
import unittest
import zipfile
from unittest import mock

from helpers import TempDirCase

from drawsmith import install


def fake_jar() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
    return buffer.getvalue()


@unittest.skipIf(shutil.which("java") is None, "java がない")
class LocalJarTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.home = self.dir / "home"
        patcher = mock.patch.dict(os.environ, {"DRAWSMITH_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_copies_and_checks_hash(self):
        data = fake_jar()
        jar = self.dir / "plantuml-mit-9.9.jar"
        jar.write_bytes(data)
        target = install.setup_plantuml(log=lambda *_: None, jar=str(jar), sha256=hashlib.sha256(data).hexdigest())
        self.assertEqual(target, self.home / "plantuml" / "plantuml-mit-9.9.jar")
        self.assertEqual(install.find_plantuml_jar(), target)

    def test_wrong_hash(self):
        jar = self.dir / "plantuml.jar"
        jar.write_bytes(fake_jar())
        with self.assertRaises(install.SetupError):
            install.setup_plantuml(log=lambda *_: None, jar=str(jar), sha256="0" * 64)
        self.assertFalse((self.home / "plantuml" / "plantuml.jar").exists())

    def test_not_a_jar(self):
        jar = self.dir / "plantuml.jar"
        jar.write_text("hello", encoding="utf-8")
        with self.assertRaises(install.SetupError):
            install.setup_plantuml(log=lambda *_: None, jar=str(jar))

    def test_replaces_older_jar(self):
        (self.home / "plantuml").mkdir(parents=True)
        (self.home / "plantuml" / "plantuml-old.jar").write_bytes(fake_jar())
        jar = self.dir / "plantuml-new.jar"
        jar.write_bytes(fake_jar())
        install.setup_plantuml(log=lambda *_: None, jar=str(jar))
        self.assertEqual(sorted(p.name for p in (self.home / "plantuml").iterdir()), ["plantuml-new.jar"])



class PinnedEnginesTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.home = self.dir / "home"
        patcher = mock.patch.dict(os.environ, {"DRAWSMITH_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lock_matches_pin(self):
        import json

        package = json.loads((install.MERMAID_LOCK_DIR / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((install.MERMAID_LOCK_DIR / "package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(package["dependencies"]["@mermaid-js/mermaid-cli"], install.MERMAID_CLI_VERSION)
        self.assertEqual(lock["packages"][""]["dependencies"], package["dependencies"])
        self.assertEqual(lock["packages"]["node_modules/@mermaid-js/mermaid-cli"]["version"], install.MERMAID_CLI_VERSION)
        # Every package in the lock carries an integrity hash for npm ci to check.
        missing = [name for name, entry in lock["packages"].items() if name and "integrity" not in entry and not entry.get("link")]
        self.assertEqual(missing, [])

    def run_mermaid_setup(self, browser):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return mock.Mock(returncode=0, stderr="")

        with mock.patch.object(install.shutil, "which", return_value="npm"), \
                mock.patch.object(install, "find_browser", return_value=browser), \
                mock.patch.object(install.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(install, "installed_mermaid_version", return_value=install.MERMAID_CLI_VERSION):
            install.setup_mermaid(log=lambda *_: None)
        return calls

    def test_mermaid_installed_from_the_lock(self):
        [(cmd, kwargs)] = self.run_mermaid_setup(browser="chrome.exe")
        self.assertEqual(cmd[1], "ci")
        self.assertIn("--ignore-scripts", cmd)  # nothing from the dependencies runs at install time
        self.assertEqual(kwargs["env"]["PUPPETEER_SKIP_DOWNLOAD"], "1")
        self.assertTrue((self.home / "mermaid" / "package-lock.json").is_file())

    def test_scripts_run_only_when_a_browser_must_be_downloaded(self):
        [(cmd, _)] = self.run_mermaid_setup(browser=None)
        self.assertNotIn("--ignore-scripts", cmd)

    def test_plantuml_hash_mismatch_refused(self):
        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(install.shutil, "which", return_value="java"), \
                mock.patch.object(install.urllib.request, "urlopen", return_value=Response(b"not the jar")):
            with self.assertRaises(install.SetupError) as ctx:
                install.setup_plantuml(log=lambda *_: None)
        self.assertIn("固定した値と合わない", str(ctx.exception))
        self.assertEqual(list((self.home / "plantuml").glob("*")), [])


if __name__ == "__main__":
    unittest.main()
