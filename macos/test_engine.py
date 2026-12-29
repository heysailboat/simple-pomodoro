"""Engine tests. Run from the macos/ folder:  python3 -m unittest -v"""

import unittest

from pomodoro_engine import (
    FINISHED, IDLE, PAUSED, RUNNING, Block, Engine, format_clock, format_minutes, valid_minutes,
)


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def make(blocks=None, cycles=0):
    clock = FakeClock()
    blocks = blocks or [Block("Work 1", 25), Block("Work 2", 25), Block("Break", 5)]
    return Engine(blocks, cycles, clock), clock


class Formatting(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(format_clock(1500), "25:00")
        self.assertEqual(format_clock(0), "00:00")
        self.assertEqual(format_clock(59.2), "01:00")  # rounds up
        self.assertEqual(format_clock(3725), "1:02:05")
        self.assertEqual(format_clock(-5), "00:00")

    def test_minutes(self):
        self.assertEqual(format_minutes(25), "25")
        self.assertEqual(format_minutes(2.5), "2.5")

    def test_valid_minutes(self):
        for good in (1, 0.5, "25", 1440):
            self.assertTrue(valid_minutes(good), good)
        for bad in (0, -1, "abc", None, float("nan"), float("inf"), 1441):
            self.assertFalse(valid_minutes(bad), bad)


class Basics(unittest.TestCase):
    def test_start_pause_resume_keeps_time(self):
        e, c = make()
        e.start()
        c.advance(60)
        self.assertAlmostEqual(e.remaining(), 1440)
        e.pause()
        c.advance(600)  # paused time must not count
        self.assertAlmostEqual(e.remaining(), 1440)
        self.assertEqual(e.state, PAUSED)
        e.start()
        c.advance(40)
        self.assertAlmostEqual(e.remaining(), 1400)

    def test_natural_advance_emits_event_and_carries_small_overshoot(self):
        e, c = make()
        events = []
        e.on_event.append(events.append)
        e.start()
        c.advance(1500.5)
        self.assertTrue(e.tick())
        self.assertEqual(e.block_index, 1)
        self.assertEqual(events[0].kind, "block_complete")
        self.assertEqual(events[0].block.name, "Work 1")
        self.assertEqual(events[0].next_block.name, "Work 2")
        self.assertAlmostEqual(e.remaining(), 1499.5)  # 0.5s overshoot carried over

    def test_long_gap_advances_only_one_block(self):
        e, c = make()
        events = []
        e.on_event.append(events.append)
        e.start()
        c.advance(3 * 3600)  # Mac slept for three hours
        e.tick()
        self.assertEqual(e.block_index, 1)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(e.remaining(), 1500)  # fresh block, no stale carry-over

    def test_cycles_and_finish(self):
        e, c = make([Block("Work", 1), Block("Break", 1)], cycles=2)
        events = []
        e.on_event.append(events.append)
        e.start()
        for _ in range(4):
            c.advance(60)
            e.tick()
        self.assertEqual(e.state, FINISHED)
        self.assertEqual(events[-1].kind, "sequence_complete")
        self.assertTrue(events[-1].natural)
        self.assertEqual(e.remaining(), 0)
        self.assertEqual(e.progress, 1.0)

    def test_infinite_cycles_wrap(self):
        e, c = make([Block("Work", 1), Block("Break", 1)], cycles=0)
        e.start()
        for _ in range(5):
            c.advance(60)
            e.tick()
        self.assertEqual(e.state, RUNNING)
        self.assertEqual(e.cycle_number, 3)
        self.assertEqual(e.block_index, 1)

    def test_start_after_finish_restarts(self):
        e, c = make([Block("Only", 1)], cycles=1)
        e.start()
        c.advance(61)
        e.tick()
        self.assertEqual(e.state, FINISHED)
        e.start()
        self.assertEqual(e.state, RUNNING)
        self.assertEqual(e.cycle_number, 1)
        self.assertAlmostEqual(e.remaining(), 60)

    def test_skip_is_not_natural(self):
        e, c = make()
        events = []
        e.on_event.append(events.append)
        e.skip()
        self.assertEqual(e.block_index, 1)
        self.assertEqual(e.state, IDLE)
        self.assertEqual(events, [])  # skipping never fires a "block complete" notification
        e.skip()
        e.cycles_total = 1
        e.skip()
        self.assertEqual(e.state, FINISHED)
        self.assertFalse(events[-1].natural)

    def test_skip_while_running_starts_next_block_now(self):
        e, c = make()
        e.start()
        c.advance(100)
        e.skip()
        self.assertEqual(e.state, RUNNING)
        self.assertAlmostEqual(e.remaining(), 1500)

    def test_reset(self):
        e, c = make()
        e.start()
        e.skip()
        e.reset()
        self.assertEqual((e.state, e.block_index, e.cycle_number), (IDLE, 0, 1))
        self.assertAlmostEqual(e.remaining(), 1500)

    def test_one_and_two_block_sequences(self):
        e, c = make([Block("Solo", 10)])
        e.start()
        c.advance(600)
        e.tick()
        self.assertEqual((e.block_index, e.cycle_number), (0, 2))
        e2, _ = make([Block("A", 1), Block("B", 1)])
        self.assertEqual(e2.next_block.name, "B")

    def test_progress(self):
        e, c = make([Block("A", 10)])
        e.start()
        c.advance(150)
        self.assertAlmostEqual(e.progress, 0.25)

    def test_listener_exception_does_not_break_engine(self):
        e, c = make()
        e.on_change.append(lambda: 1 / 0)
        e.start()
        self.assertEqual(e.state, RUNNING)


class Editing(unittest.TestCase):
    def test_set_minutes_idle_updates_display(self):
        e, _ = make()
        self.assertTrue(e.set_minutes(0, 30))
        self.assertAlmostEqual(e.remaining(), 1800)
        self.assertFalse(e.set_minutes(0, -3))
        self.assertFalse(e.set_minutes(9, 5))

    def test_set_minutes_running_applies_next_time(self):
        e, c = make()
        e.start()
        c.advance(10)
        e.set_minutes(0, 50)
        self.assertAlmostEqual(e.remaining(), 1490)

    def test_set_name(self):
        e, _ = make()
        self.assertTrue(e.set_name(0, "  Focus "))
        self.assertEqual(e.blocks[0].name, "Focus")
        self.assertFalse(e.set_name(0, "   "))

    def test_move_with_identical_blocks_tracks_current_correctly(self):
        # Regression: dataclass equality made .index() pick the wrong twin.
        e, _ = make([Block("Work", 25), Block("Work", 25), Block("Break", 5)])
        e.skip()
        e.start()
        marker = e.blocks[1]
        e.move_block(1, -1)
        self.assertIs(e.current, marker)
        self.assertEqual(e.block_index, 0)
        e.move_block(0, 1)
        self.assertIs(e.current, marker)

    def test_move_other_block_across_current(self):
        e, _ = make()
        e.skip()
        e.start()
        cur = e.current
        e.move_block(0, 1)  # swaps 0 and 1: current moves to 0
        self.assertIs(e.current, cur)
        e.move_block(1, -1)
        self.assertIs(e.current, cur)

    def test_move_out_of_range(self):
        e, _ = make()
        self.assertIsNone(e.move_block(0, -1))
        self.assertIsNone(e.move_block(2, 1))

    def test_remove(self):
        e, _ = make()
        e.block_index = 2
        self.assertTrue(e.remove_block(0))
        self.assertEqual(e.block_index, 1)
        self.assertEqual(e.current.name, "Break")
        self.assertTrue(e.remove_block(1))  # removes the current (last) block
        self.assertEqual(e.block_index, 0)
        self.assertFalse(e.remove_block(0))  # never drop the last block
        self.assertEqual(len(e.blocks), 1)

    def test_remove_current_running_restarts_replacement(self):
        e, c = make()
        e.start()
        c.advance(100)
        e.remove_block(0)
        self.assertEqual(e.current.name, "Work 2")
        self.assertAlmostEqual(e.remaining(), 1500)

    def test_add_block(self):
        e, _ = make()
        idx = e.add_block()
        self.assertEqual(idx, 3)
        self.assertEqual(len(e.blocks), 4)
        e.block_index = 1
        e.add_block(0)
        self.assertEqual(e.block_index, 2)  # current block shifted, still the same one
        self.assertEqual(e.current.name, "Work 2")

    def test_load_sequence(self):
        e, _ = make()
        e.start()
        self.assertTrue(e.load_sequence([("Focus", 50), {"name": "Rest", "minutes": 10}], 3))
        self.assertEqual((e.state, e.cycles_total, len(e.blocks)), (IDLE, 3, 2))
        self.assertFalse(e.load_sequence([("", 5)]))
        self.assertFalse(e.load_sequence([("A", -1)]))
        self.assertFalse(e.load_sequence([]))
        self.assertEqual(len(e.blocks), 2)  # failed loads leave the sequence untouched

    def test_set_cycles_clamps(self):
        e, _ = make()
        e.set_cycles(-4)
        self.assertEqual(e.cycles_total, 0)
        e.set_cycles("abc")
        self.assertEqual(e.cycles_total, 0)
        e.set_cycles(10 ** 6)
        self.assertEqual(e.cycles_total, 9999)


    def test_reordering_a_fresh_sequence_starts_with_the_new_first_block(self):
        e, _ = make([Block("A", 25), Block("B", 10)])
        e.move_block(0, 1)
        self.assertEqual(e.current.name, "B")
        self.assertAlmostEqual(e.remaining(), 600)

    def test_editing_minutes_mid_block_leaves_progress_alone(self):
        e, c = make()
        e.start()
        c.advance(600)
        for minutes in (60, 5):
            e.set_minutes(0, minutes)
            self.assertAlmostEqual(e.progress, 0.4)
        e.reset()
        self.assertAlmostEqual(e.remaining(), 300)  # the edit applies from the next start
        self.assertEqual(e.progress, 0)

    def test_block_limit(self):
        e, _ = make()
        while e.add_block() is not None:
            pass
        self.assertEqual(len(e.blocks), 40)

    def test_unchanged_edits_do_not_notify(self):
        e, _ = make()
        calls = []
        e.on_change.append(lambda: calls.append(1))
        e.set_name(0, "Work 1")
        e.set_minutes(0, "25")
        e.set_cycles(0)
        self.assertEqual(calls, [])

    def test_pasted_name_becomes_one_line(self):
        e, _ = make()
        e.set_name(0, " Deep\n\twork  ")
        self.assertEqual(e.blocks[0].name, "Deep work")


class Persistence(unittest.TestCase):
    def test_failed_restore_leaves_a_clean_timer(self):
        e, c = make()
        e.start()
        e.skip()
        snap = e.snapshot()
        c.advance(99999)
        e2 = Engine(e.blocks, 0, c)
        self.assertFalse(e2.restore(snap))
        self.assertEqual((e2.block_index, e2.cycle_number), (0, 1))

    def test_paused_edit_survives_relaunch(self):
        e, c = make()
        e.start()
        c.advance(300)
        e.pause()
        e.set_minutes(0, 5)
        e2 = Engine(e.blocks, 0, c)
        self.assertTrue(e2.restore(e.snapshot()))
        self.assertAlmostEqual(e2.remaining(), 1200)
        self.assertAlmostEqual(e2.progress, 0.2)

    def test_old_snapshot_without_duration(self):
        e, _ = make()
        self.assertTrue(e.restore({"state": "paused", "block_index": 0, "cycle_number": 1, "remaining": 750}))
        self.assertAlmostEqual(e.progress, 0.5)

    def test_roundtrip_running(self):
        e, c = make()
        e.start()
        c.advance(100)
        e.skip()
        snap = e.snapshot()
        e2 = Engine([Block("Work 1", 25), Block("Work 2", 25), Block("Break", 5)], 0, c)
        self.assertTrue(e2.restore(snap))
        self.assertEqual((e2.state, e2.block_index), (RUNNING, 1))
        self.assertAlmostEqual(e2.remaining(), e.remaining())

    def test_roundtrip_paused(self):
        e, c = make()
        e.start()
        c.advance(300)
        e.pause()
        e2, _ = make()
        self.assertTrue(e2.restore(e.snapshot()))
        self.assertEqual(e2.state, PAUSED)
        self.assertAlmostEqual(e2.remaining(), 1200)

    def test_expired_running_is_discarded(self):
        e, c = make()
        e.start()
        snap = e.snapshot()
        c.advance(99999)
        e2 = Engine(e.blocks, 0, c)
        self.assertFalse(e2.restore(snap))
        self.assertEqual(e2.state, IDLE)

    def test_garbage_is_rejected(self):
        e, _ = make()
        for bad in (None, {}, {"state": "running"}, {"state": "idle", "block_index": 0, "cycle_number": 1, "remaining": 5},
                    {"state": "paused", "block_index": 99, "cycle_number": 1, "remaining": 5},
                    {"state": "paused", "block_index": 0, "cycle_number": 0, "remaining": 5},
                    {"state": "paused", "block_index": 0, "cycle_number": 1, "remaining": float("nan")}):
            self.assertFalse(e.restore(bad), bad)
            self.assertEqual(e.state, IDLE)


if __name__ == "__main__":
    unittest.main()
