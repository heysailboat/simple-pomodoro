"""Store + layout tests.  Run from macos/:  python3 -m unittest -v"""

import json
import os
import tempfile
import unittest

from pomodoro_layout import strip_layout
from pomodoro_store import (
    default_state, load_state, sanitize_blocks, sanitize_presets, sanitize_settings, sanitize_state, save_state,
    upsert_preset,
)


class Sanitising(unittest.TestCase):
    def test_blocks_drop_garbage(self):
        raw = [{"name": " Work ", "minutes": "25"}, {"name": "", "minutes": 5}, {"name": "X", "minutes": -1},
               "nope", {"name": "Y", "minutes": float("nan")}, {"name": "Z" * 200, "minutes": 5}]
        out = sanitize_blocks(raw)
        self.assertEqual([b["name"][:4] for b in out], ["Work", "ZZZZ"])
        self.assertEqual(out[0]["minutes"], 25.0)
        self.assertEqual(len(out[1]["name"]), 48)

    def test_presets_dedupe_and_validate(self):
        good = {"name": "A", "blocks": [{"name": "w", "minutes": 5}], "cycles": "3"}
        out = sanitize_presets([good, dict(good, name="a"), {"name": "B", "blocks": []}, 7])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["cycles"], 3)

    def test_settings(self):
        s = sanitize_settings({"theme": "neon", "dock_icon": "yes", "sound": False})
        self.assertEqual(s["theme"], "auto")
        self.assertTrue(s["dock_icon"])
        self.assertFalse(s["sound"])

    def test_state_falls_back_to_defaults(self):
        for raw in (None, [], "x", {"sequence": {"blocks": "bad"}}):
            st = sanitize_state(raw)
            self.assertTrue(len(st["sequence"]["blocks"]) >= 1)
            self.assertTrue(len(st["presets"]) >= 1)

    def test_explicit_empty_presets_respected(self):
        self.assertEqual(sanitize_state({"presets": []})["presets"], [])

    def test_defaults_are_independent_copies(self):
        a, b = default_state(), default_state()
        a["sequence"]["blocks"][0]["name"] = "changed"
        self.assertNotEqual(b["sequence"]["blocks"][0]["name"], "changed")


class Presets(unittest.TestCase):
    def entry(self, name, minutes=5):
        return {"name": name, "blocks": [{"name": "w", "minutes": minutes}], "cycles": 0}

    def test_replace_keeps_position(self):
        out = upsert_preset([self.entry("A"), self.entry("B")], self.entry("a", 9))
        self.assertEqual([p["name"] for p in out], ["a", "B"])
        self.assertEqual(out[0]["blocks"][0]["minutes"], 9)

    def test_invalid_or_full_is_reported(self):
        self.assertIsNone(upsert_preset([], self.entry("  ")))
        full = [self.entry(str(i)) for i in range(50)]
        self.assertIsNone(upsert_preset(full, self.entry("one more")))
        self.assertEqual(len(upsert_preset(full, self.entry("7", 9))), 50)


class Disk(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "state.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_missing_file_gives_defaults(self):
        self.assertEqual(load_state(self.path), default_state())

    def test_roundtrip(self):
        st = default_state()
        st["settings"]["theme"] = "dark"
        st["sequence"]["cycles"] = 4
        self.assertTrue(save_state(self.path, st))
        self.assertEqual(load_state(self.path)["settings"]["theme"], "dark")
        self.assertEqual(load_state(self.path)["sequence"]["cycles"], 4)
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.path)) if f.endswith(".tmp")], [])

    def test_corrupt_file_is_moved_aside(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            fh.write("{not json")
        self.assertEqual(load_state(self.path), default_state())
        self.assertTrue(os.path.exists(self.path + ".corrupt"))

    def test_hand_edited_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            json.dump({"sequence": {"blocks": [{"name": "Only", "minutes": 7}], "cycles": 2}, "settings": {"sound": False}}, fh)
        st = load_state(self.path)
        self.assertEqual(st["sequence"]["blocks"], [{"name": "Only", "minutes": 7.0}])
        self.assertFalse(st["settings"]["sound"])
        self.assertTrue(st["settings"]["notifications"])
        self.assertTrue(st["settings"]["open_window"])  # keys added later get defaults
        self.assertFalse(st["settings"]["keep_on_top"])

    def test_save_failure_returns_false(self):
        self.assertFalse(save_state(self.path, {"x": object()}))


class StripLayout(unittest.TestCase):
    def check_fills(self, durations, width, gap=3.0):
        segs = strip_layout(durations, width, gap)
        end = segs[-1][0] + segs[-1][1]
        self.assertAlmostEqual(end, width, places=6)
        if len(segs) > 1:
            actual_gap = segs[1][0] - (segs[0][0] + segs[0][1])
            self.assertLessEqual(actual_gap, gap + 1e-9)  # gap may shrink, never grow
            for (x1, w1), (x2, _) in zip(segs, segs[1:]):
                self.assertAlmostEqual(x1 + w1 + actual_gap, x2, places=6)  # gaps stay uniform
        return segs

    def test_proportional(self):
        segs = self.check_fills([25, 25, 5], 280)
        self.assertAlmostEqual(segs[0][1], segs[1][1])
        self.assertGreater(segs[0][1], segs[2][1] * 4)

    def test_min_width_enforced(self):
        segs = self.check_fills([1, 100], 280)
        self.assertGreaterEqual(segs[0][1], 8.0)

    def test_single_and_empty(self):
        self.assertEqual(strip_layout([], 100), [])
        self.assertEqual(self.check_fills([25], 100), [(0.0, 100.0)])

    def test_too_many_blocks_still_fits(self):
        self.check_fills([5] * 60, 100)


if __name__ == "__main__":
    unittest.main()
