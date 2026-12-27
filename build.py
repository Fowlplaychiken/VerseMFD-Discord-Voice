"""Build the standalone Windows x64 companion from two pinned local archives."""

from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from discord_voice import valid_app_id
from package_module import module_bytes

ROOT = Path(__file__).resolve().parent
RUNTIME_NAME = "python-3.15.3-embed-amd64.zip"
# See docs/packaging.md for the publisher signature verification for this pin.
RUNTIME_SHA256 = "7a81e95e5d28752c0a22b3eb6511738ce22749c78d58785bcd41678477b1be50"
WHEEL_NAME = "websockets-16.1.1-py3-none-any.whl"
WHEEL_SHA256 = "6abbd3e82c731c8e531714466acd5d87b5e88ac3243465337ba71d68e23ae7e3"
WHEEL_LICENSE = "websockets-16.1.1.dist-info/licenses/LICENSE"

APPLICATION_FILES = (
    "discord_voice/__init__.py",
    "discord_voice/__main__.py",
    "discord_voice/bridge.py",
    "discord_voice/link.py",
    "discord_voice/meter.py",
    "discord_voice/oauth.py",
    "discord_voice/rpc.py",
    "discord_voice/signal_bus.py",
)
DOCUMENTS = (
    "START HERE.html",
    "LICENSE",
    "NOTICE.md",
    "README.md",
    "docs/audio-activity.md",
    "docs/discord-access.md",
    "docs/packaging.md",
    "docs/voice-comms.svg",
    "module/voice-comms/LICENSE",
)
LAUNCHERS = ("launch.py", "Start Voice Comms.cmd", "Start VerseMFD and Voice Comms.cmd", "Stop Voice Comms.cmd")
RUNTIME_REQUIRED = {
    "python.exe", "pythonw.exe", "python315.dll", "python315.zip",
    "python315._pth", "LICENSE.txt", "python.cat",
}


def verified_input(path: Path, expected: str) -> bytes:
    content = path.read_bytes()
    digest = sha256(content).hexdigest()
    if digest != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}: {digest}, expected {expected}")
    return content


def source_file(root: Path, name: str) -> bytes:
    source = root / name
    if not source.resolve().is_relative_to(root.resolve()) or source.is_symlink():
        raise ValueError(f"Source path is outside the project or is a link: {name}")
    content = source.read_bytes()
    if name.endswith(".cmd"):
        content = content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return content


def runtime_files(content: bytes) -> dict[str, bytes]:
    with ZipFile(BytesIO(content)) as runtime:
        names = runtime.namelist()
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Python archive has duplicate paths")
        if not RUNTIME_REQUIRED.issubset(names) or any(
            re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name) is None for name in names
        ):
            raise ValueError("Python archive does not have the expected embeddable layout")
        return {f"runtime/{name}": runtime.read(name) for name in names}


def build_bundle(python_zip: Path, wheel: Path, output: Path, *, root: Path = ROOT,
                 approved_voice_app_id: str | None = None) -> str:
    if approved_voice_app_id is not None and not valid_app_id(approved_voice_app_id):
        raise ValueError("Use the public numeric Discord application ID only.")
    runtime = verified_input(python_zip, RUNTIME_SHA256)
    websockets = verified_input(wheel, WHEEL_SHA256)
    files = runtime_files(runtime)
    files["Voice Comms.vmfd"] = module_bytes(root)
    files.update((name, source_file(root, name)) for name in (*APPLICATION_FILES, *DOCUMENTS))
    files.update((name, source_file(root, f"packaging/{name}")) for name in LAUNCHERS)
    if approved_voice_app_id is not None:
        # Consent always needs a separate, intentional launch. Only decimal digits
        # can enter this command. Never accept arguments from the tablet or a URL.
        normal = files["Start VerseMFD and Voice Comms.cmd"]
        slot = b"--with-versemfd\r\n"
        if normal.count(slot) != 1:
            raise ValueError("Unexpected combined launcher format")
        flags = f"--with-versemfd --voice {approved_voice_app_id} --login\r\n"
        files["Connect Discord speakers.cmd"] = normal.replace(slot, flags.encode("ascii"))
    files[f"vendor/{WHEEL_NAME}"] = websockets
    with ZipFile(BytesIO(websockets)) as dependency:
        files["licenses/websockets-LICENSE.txt"] = dependency.read(WHEEL_LICENSE)

    result = BytesIO()
    with ZipFile(result, "w") as bundle:
        for name, content in sorted(files.items()):
            info = ZipInfo(f"Voice Comms/{name}")
            bundle.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=3)
    content = result.getvalue()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as file:
        file.write(content)
    return sha256(content).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-zip", type=Path, required=True, help=f"verified local {RUNTIME_NAME}")
    parser.add_argument("--websockets-wheel", type=Path, required=True, help=f"verified local {WHEEL_NAME}")
    parser.add_argument("--output", type=Path, required=True, help="new companion ZIP path")
    parser.add_argument("--approved-voice-app-id", metavar="ID",
                        help="Include a read-only login shortcut for an app approved for rpc.voice.read.")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".zip":
        parser.error("--output must end in .zip")
    try:
        digest = build_bundle(args.python_zip, args.websockets_wheel, args.output,
                              approved_voice_app_id=args.approved_voice_app_id)
    except (BadZipFile, KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"Build failed: {exc}\n")
    print(f"{digest}  {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
