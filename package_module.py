# SPDX-License-Identifier: GPL-3.0-only
"""Build the MIT VerseMFD add-on separately from the Windows companion."""

from __future__ import annotations

import argparse
from io import BytesIO
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from discord_voice import MARKETPLACE_ID, MODULE_ID, MODULE_VERSION


ROOT = Path(__file__).resolve().parent
MODULE = MODULE_ID
PANEL = "voice-comms-panel"
FILES = ("module.json", "main.js", "LICENSE", "icon.svg", f"panels/{PANEL}/panel.json")


def module_bytes(source: Path, *, author: str | None = None, published_id: str = MODULE) -> bytes:
    if author is not None and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", author):
        raise ValueError("Use the verified Marketplace handle")
    if published_id != MODULE and (not author or published_id != MARKETPLACE_ID):
        raise ValueError("Check the Marketplace ID and author")
    root = source / "module" / MODULE
    files = {}
    for name in FILES:
        item = root / name
        if item.resolve() != item or not item.is_file():
            raise ValueError("Missing or redirected module file")
        files[f"modules/{MODULE}/{name}"] = item.read_bytes()

    meta = json.loads(files[f"modules/{MODULE}/module.json"])
    if (meta["id"] != MODULE or meta["version"] != MODULE_VERSION or meta["license"] != "MIT"
            or meta["permissions"] != {"link": True, "publish": True}):
        raise ValueError("Review version, license and permissions before building")
    panel = json.loads(files[f"modules/{MODULE}/panels/{PANEL}/panel.json"])
    if panel["id"] != PANEL or panel["license"] != meta["license"] or panel["author"] != meta["author"]:
        raise ValueError("Panel identity differs from module")
    for widget in panel["widgets"]:
        if any(tap.get("plugin") != MODULE or set(tap) != {"plugin", "command"}
               for tap in widget.get("tap", [])):
            raise ValueError("Only local companion taps are allowed")
    if author:
        # The vendor assigns a unique ID. Keep the panel ID stable so that a
        # player can replace a local copy without remaking their display.
        def rebind(data):
            if isinstance(data, list):
                return [rebind(item) for item in data]
            if isinstance(data, dict):
                return {key: published_id if key == "plugin" and value == MODULE else rebind(value)
                        for key, value in data.items()}
            if isinstance(data, str):
                return data.replace(f"plugins.{MODULE}.", f"plugins.{published_id}.")
            return data

        def encoded(data):
            return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

        meta.update(id=published_id, author=author)
        panel = rebind(panel)
        panel["author"] = author
        files[f"modules/{MODULE}/module.json"] = encoded(meta)
        files[f"modules/{MODULE}/panels/{PANEL}/panel.json"] = encoded(panel)
        files = {path.replace(f"modules/{MODULE}/", f"modules/{published_id}/", 1): data
                 for path, data in files.items()}

    manifest = {key: meta[key] for key in ("name", "id", "version", "author", "license", "description")}
    manifest.update(format=1, kind="module", app="1.0.12")
    files["vmfd.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        for name, data in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED)
    with ZipFile(result) as archive:
        if (archive.testzip() or sorted(archive.namelist()) != sorted(files) or
                any(archive.read(name) != value for name, value in files.items())):
            raise ValueError("Archive verification failed")
    return result.getvalue()


def package(out: Path, *, author: str | None = None, published_id: str = MODULE) -> Path:
    content = module_bytes(ROOT, author=author, published_id=published_id)
    out.mkdir(parents=True, exist_ok=True)
    dest = out / f"{published_id}-{MODULE_VERSION}.vmfd"
    with dest.open("xb") as file:
        file.write(content)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--market-author", help="Verified author for a separate Marketplace export")
    parser.add_argument("--market-id", default=MODULE, help="VerseMFD assigned module ID")
    args = parser.parse_args()
    path = package(args.out, author=args.market_author, published_id=args.market_id)
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
