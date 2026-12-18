"""DOM regressions, without Chrome.

Run npm install --prefix venv/dom-tests --no-package-lock jsdom@31.0.1,
then set NODE_PATH to the absolute venv/dom-tests/node_modules directory.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import gametora_scripts


class GameToraDOMTests(unittest.TestCase):
    def test_live_and_legacy_event_layouts(self):
        if not shutil.which("node"):
            self.skipTest("Node.js is required for DOM tests")
        available = subprocess.run(
            ["node", "-e", "require('jsdom')"], capture_output=True,
        )
        if available.returncode:
            self.skipTest("Install jsdom and set NODE_PATH to its node_modules directory")

        focus = gametora_scripts.FOCUS_EVENT_MODERN_JS
        extraction = focus.split("state.extract = () =>", 1)[1].split("state.ensureOpen =", 1)[0]
        search = gametora_scripts.EVENTS_WINDOW_SEARCH_JS
        configure = gametora_scripts.FRAME_CONFIGURE_VIEWER_JS
        helper = (ROOT / "umalauncher/_assets/training_helper/index.html").read_text(encoding="utf-8")
        tokenizer = helper.split("function appendSemanticTokens", 1)[1].split("function appendSemanticText", 1)[0]
        formatter = helper.split("function appendSemanticText", 1)[1].split("window.UL_APPEND_REWARD_TEXT", 1)[0]
        result = subprocess.run(
            ["node", str(ROOT / "tests/gametora_dom.cjs")],
            input=json.dumps({
                "extraction": extraction,
                "search": search,
                "configure": configure,
                "tokenizer": tokenizer,
                "formatter": formatter,
            }),
            text=True, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run(
            ["node", str(ROOT / "tests/event_sources_dom.cjs"),
             str(ROOT / "umalauncher/_assets/training_helper/index.html")],
            text=True, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        result = subprocess.run(
            ["node", str(ROOT / "tests/skill_window_dom.cjs"),
             str(ROOT / "umalauncher/_assets/training_helper/index.html")],
            input=json.dumps({"bridge": gametora_scripts.SKILL_WINDOW_BRIDGE_JS,
                              "selection": gametora_scripts.SKILL_WINDOW_SELECTION_JS,
                              "status": gametora_scripts.SKILL_WINDOW_STATUS_JS}),
            text=True, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
