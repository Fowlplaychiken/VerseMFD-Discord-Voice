# SPDX-License-Identifier: GPL-3.0-only
"""Exercise both official identities without opening a listener or a live app."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import json
import os

from discord_voice import MARKETPLACE_ID, MODULE_ID, link
from package_module import PANEL, package


class DistributionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="voice-test-")))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.base = self.root / "Packages" / link.FAMILY / "LocalState" / "links"
        self.base.mkdir(parents=True)

    def descriptor(self, identity, *, claimed=None):
        stub = {"app": "VerseMFD", "module": claimed or identity, "token": "b"*32, "port": 29614}
        (self.base / (identity + ".json")).write_text(json.dumps(stub), encoding="utf-8")

    def test_marketplace_exports_no_other_module_or_cross_bound_commands(self):
        for module in (MODULE_ID, MARKETPLACE_ID):
            output = package(self.root, published_id=module, author="Example" if module == MARKETPLACE_ID else None)
            with ZipFile(output) as z:
                base = "modules/" + module + "/"
                self.assertEqual(len(z.namelist()), 6)
                self.assertEqual(json.loads(z.read("vmfd.json"))["id"], module)
                spec = json.loads(z.read(base + "module.json"))
                self.assertEqual(spec["id"], module)
                self.assertEqual(spec["license"], "MIT")
                self.assertEqual(spec["permissions"], {"link": True, "publish": True})
                panel = json.loads(z.read(base + "panels/" + PANEL + "/panel.json"))
                self.assertEqual(panel["id"], PANEL)
                self.assertEqual(panel["author"], spec["author"])
                actions = []
                for widget in panel["widgets"]:
                    for op in widget.get("tap", []):
                        self.assertEqual(op["plugin"], module)
                        actions.append(op["command"])
                self.assertEqual(sorted(actions), ["focus_lower", "focus_off", "focus_silence",
                                                   "headset_toggle", "mic_toggle"])
                rendered = json.dumps(panel)
                for point in spec["values"]:
                    self.assertIn(f"plugins.{module}.{point['path']}", rendered)
                if module == MARKETPLACE_ID:
                    self.assertNotIn("plugins.voice-comms.", rendered)
        with self.assertRaises(ValueError):
            package(self.root, author="Example", published_id=MODULE_ID + "-other")

    def test_no_guessing_and_no_token_in_repr(self):
        self.descriptor(MODULE_ID + "-other")
        with self.assertRaises(link.NotReady):
            link.read_link()
        self.descriptor(MARKETPLACE_ID)
        one = link.read_link()
        self.assertEqual(one.module, MARKETPLACE_ID)
        self.assertNotIn("b"*32, repr(one))
        self.descriptor(MODULE_ID)
        with self.assertRaises(link.NotReady):
            link.read_link()
        self.assertEqual(link.read_link(MODULE_ID).module, MODULE_ID)

    def test_wrong_descriptor_id_stops_before_connect(self):
        self.descriptor(MARKETPLACE_ID, claimed=MODULE_ID)
        with self.assertRaises(link._Invalid):
            link.read_link()
        with self.assertRaises(link._Invalid):
            link.read_link("../another")
