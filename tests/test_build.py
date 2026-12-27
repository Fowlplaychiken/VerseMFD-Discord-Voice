from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build
import package_module


def archive_bytes(files):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


class PortableBuildTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(prefix="Voice Comms "))
        self.root = Path(temp) / "source"
        self.runtime = {name: f"original {name}".encode() for name in build.RUNTIME_REQUIRED}
        self.runtime["python315._pth"] = b"python315.zip\r\n.\r\n#import site\r\n"
        self.runtime["optional.pyd"] = b"original extension"
        self.runtime["_ctypes.pyd"] = b"standard library extension"
        self.wheel_license = b"wheel license fixture"
        self.inputs = Path(temp) / "vendor inputs"
        self.inputs.mkdir()
        self.embed = self.inputs / build.RUNTIME_NAME
        self.wheel = self.inputs / build.WHEEL_NAME
        self.output = Path(temp) / "output" / "Companion.zip"
        self.embed.write_bytes(archive_bytes(self.runtime))
        self.wheel.write_bytes(archive_bytes({
            build.WHEEL_LICENSE: self.wheel_license,
            "websockets/__init__.py": b"VERSION = 'wheel-fixture'\n",
        }))
        self.enterContext(patch.object(build, "RUNTIME_SHA256", sha256(self.embed.read_bytes()).hexdigest()))
        self.enterContext(patch.object(build, "WHEEL_SHA256", sha256(self.wheel.read_bytes()).hexdigest()))
        for name in (*build.APPLICATION_FILES, *build.DOCUMENTS):
            dest = self.root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(f"reviewed file {name}".encode())
        for name in package_module.FILES:
            item = Path("module") / package_module.MODULE / name
            (self.root / item).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build.ROOT / item, self.root / item)
        (self.root / "discord_voice/__init__.py").write_text("", encoding="utf-8")
        (self.root / "discord_voice/credentials.json").write_text("private", encoding="utf-8")
        (self.root / "discord_voice/unreviewed.py").write_text("unsupported", encoding="utf-8")
        (self.root / "discord_voice/__main__.py").write_text(
            "import json, sys, websockets\n"
            "def main():\n"
            "    print(json.dumps([sys.argv[1:], websockets.VERSION]))\n"
            "    return 0\n", encoding="utf-8",
        )
        for name in build.LAUNCHERS:
            dest = self.root / "packaging" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build.ROOT / "packaging" / name, dest)

    def assemble(self, output=None):
        return build.build_bundle(self.embed, self.wheel, output or self.output, root=self.root)

    def test_bundle_uses_only_allowlisted_source_and_unmodified_supplier_bytes(self):
        digest = self.assemble()
        self.assertEqual(sha256(self.output.read_bytes()).hexdigest(), digest)
        with ZipFile(self.output) as result:
            payload = "Voice Comms/"
            expected = [*build.APPLICATION_FILES, *build.DOCUMENTS, *build.LAUNCHERS, "Voice Comms.vmfd"]
            expected.extend(f"runtime/{name}" for name in self.runtime)
            expected.extend((f"vendor/{build.WHEEL_NAME}", "licenses/websockets-LICENSE.txt"))
            self.assertEqual(set(result.namelist()), {payload + name for name in expected})
            for name, original in self.runtime.items():
                self.assertEqual(result.read(payload + f"runtime/{name}"), original)
            self.assertEqual(result.read(payload + f"vendor/{build.WHEEL_NAME}"), self.wheel.read_bytes())
            self.assertEqual(result.read(payload + "licenses/websockets-LICENSE.txt"), self.wheel_license)
            self.assertIn(b"pythonw.exe", result.read(payload + "Start Voice Comms.cmd"))
            self.assertIn(b"\r\n", result.read(payload + "Start Voice Comms.cmd"))
            self.assertNotIn(b"--login", result.read(payload + "Start Voice Comms.cmd"))
            self.assertIn(b"--stop", result.read(payload + "Stop Voice Comms.cmd"))
            combo = result.read(payload + "Start VerseMFD and Voice Comms.cmd")
            self.assertIn(b"--with-versemfd\r\n", combo)
            self.assertNotIn(b"--login", combo)
            self.assertNotIn(b"--with-versemfd", result.read(payload + "Start Voice Comms.cmd"))
            self.assertNotIn(payload + "Connect Discord speakers.cmd", result.namelist())
            self.assertIn(payload + "START HERE.html", result.namelist())

    def test_one_offline_panel_matches_standalone_download(self):
        self.assemble()
        standalone = package_module.package(self.root / "standalone")
        with ZipFile(self.output) as bundle:
            self.assertEqual([n for n in bundle.namelist() if n.endswith(".vmfd")],
                             ["Voice Comms/Voice Comms.vmfd"])
            self.assertEqual(bundle.read("Voice Comms/Voice Comms.vmfd"), standalone.read_bytes())
        for doc in ("README.md", "START HERE.html"):
            self.assertIn("Voice Comms.vmfd", (build.ROOT / doc).read_text(encoding="utf-8"))

    def test_missing_panel_cannot_produce_an_incomplete_bundle(self):
        (self.root / "module" / package_module.MODULE / "main.js").unlink()
        with self.assertRaisesRegex(ValueError, "Missing or redirected"):
            self.assemble()
        self.assertFalse(self.output.exists())

    def test_speaker_build_has_one_explicit_read_only_launcher(self):
        app_id = "123456789012345678"
        build.build_bundle(self.embed, self.wheel, self.output, root=self.root,
                           approved_voice_app_id=app_id)
        with ZipFile(self.output) as result:
            commands = {k: result.read(k) for k in result.namelist() if k.endswith(".cmd")}
            speakers = commands.pop("Voice Comms/Connect Discord speakers.cmd")
            normal = commands["Voice Comms/Start VerseMFD and Voice Comms.cmd"]
            self.assertEqual(speakers, normal.replace(
                b"--with-versemfd\r\n", b"--with-versemfd --voice 123456789012345678 --login\r\n"))
            self.assertIn(b"--login", speakers)
            self.assertNotIn(b"--controls", speakers)
            for value in commands.values():
                self.assertNotIn(b"--login", value)
                self.assertNotIn(app_id.encode(), value)

    def test_public_id_must_be_plain_ascii_digits_before_any_output(self):
        for value in ("", "0", "001", "1 --controls", "9&echo", "2\n", "３", "1" * 21,
                      "18446744073709551616", 1, True):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "application ID"):
                build.build_bundle(self.embed, self.wheel, self.output, root=self.root,
                                   approved_voice_app_id=value)
            self.assertFalse(self.output.exists())

    def test_guide_opens_offline_and_does_not_offer_a_login_in_meter_build(self):
        guide = (build.ROOT / "START HERE.html").read_text(encoding="utf-8")
        for item in ("Start VerseMFD and Voice Comms.cmd", "Stop Voice Comms.cmd",
                     "notifications", "SC Radio", "Discord", "Add-ons", "speaking",
                     "microphone controls need separate permission"):
            self.assertIn(item, guide)
        self.assertNotRegex(guide.casefold(), r"<(?:script|iframe|form)\b|src=[\"'](?:http|//)")
        self.assertNotIn("Connect Discord speakers.cmd", guide)

    def test_build_is_reproducible_and_never_overwrites_an_archive(self):
        first = self.assemble()
        repeat = self.output.with_name("repeat.zip")
        self.assertEqual(self.assemble(repeat), first)
        self.assertEqual(repeat.read_bytes(), self.output.read_bytes())
        with self.assertRaises(FileExistsError):
            self.assemble()
        self.assertEqual(sha256(self.output.read_bytes()).hexdigest(), first)

    def test_wrong_runtime_hash_prevents_output(self):
        self.embed.write_bytes(self.embed.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch.*embed-amd64.zip"):
            self.assemble()
        self.assertFalse(self.output.parent.exists())

    def test_wrong_wheel_hash_prevents_output(self):
        self.wheel.write_bytes(self.wheel.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch.*py3-none-any.whl"):
            self.assemble()
        self.assertFalse(self.output.parent.exists())

    def test_runtime_layout_rejects_escape_and_case_collision(self):
        for other in ("../outside.dll", "PYTHON.EXE"):
            with self.subTest(other=other), self.assertRaises(ValueError):
                build.runtime_files(archive_bytes({**self.runtime, other: b"new"}))

    def test_portable_bootstrap_imports_under_isolation_and_passes_arguments(self):
        self.assemble()
        isolated = self.output.parent / "extracted signal companion"
        with ZipFile(self.output) as result:
            result.extractall(isolated)
        launch = isolated / "Voice Comms" / "launch.py"
        for args in ([], ["--check"], ["--stop"], ["--voice", "12345", "--login"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    [sys.executable, "-I", "-S", "-B", str(launch), *args], check=True,
                    cwd=self.root, capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(json.loads(result.stdout), [args, "wheel-fixture"])


if __name__ == "__main__":
    unittest.main()
