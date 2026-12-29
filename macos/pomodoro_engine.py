"""UI-free timer engine for Pomodoro Sequence.

Pure Python 3.9+, standard library only. The engine knows nothing about
windows, menu bars or notifications: front-ends read its state and call its
methods, and it tells them about notable moments through two callback lists.

Time model
----------
A running timer stores an *absolute end timestamp* taken from ``clock``
(``time.time`` by default) instead of counting ticks. That means:

* ticks can be late (App Nap, a busy run loop) without the timer drifting;
* a Mac that sleeps mid-block keeps "elapsed" time, like a kitchen timer;
* the state can be written to disk and restored after a relaunch.

If the app wakes up long after a block ended, only *one* block advances and
the next block starts fresh from "now" (no chain of stale notifications).
Small overshoots (< CATCHUP_SECONDS) are carried into the next block so that
normal tick jitter never accumulates.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

IDLE = "idle"
RUNNING = "running"
PAUSED = "paused"
FINISHED = "finished"
STATES = (IDLE, RUNNING, PAUSED, FINISHED)

MAX_MINUTES = 24 * 60
MAX_CYCLES = 9999
MAX_BLOCKS = 40
MAX_NAME = 48
CATCHUP_SECONDS = 2.0


def valid_minutes(value: Any) -> bool:
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(minutes) and 0 < minutes <= MAX_MINUTES


def clean_name(value: Any) -> str:
    """Single line, no stray whitespace, bounded length (pasted text can contain anything)."""
    return " ".join(str(value or "").split())[:MAX_NAME].strip()


@dataclass(eq=False)  # identity equality: two identical-looking blocks stay distinct
class Block:
    name: str
    minutes: float

    @property
    def seconds(self) -> float:
        return max(1.0, float(self.minutes) * 60.0)


@dataclass
class Event:
    kind: str  # "block_complete" | "sequence_complete"
    block: Block  # the block that just ended
    next_block: Optional[Block] = None
    natural: bool = True  # False when caused by the user pressing Skip
    cycles_total: int = 0


def format_clock(seconds: float) -> str:
    """MM:SS (or H:MM:SS), rounding *up* so 0:00 only shows when truly done."""
    total = int(math.ceil(max(0.0, seconds) - 1e-6))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"


def format_minutes(minutes: float) -> str:
    minutes = float(minutes)
    return str(int(minutes)) if minutes.is_integer() else f"{minutes:g}"


class Engine:
    def __init__(
        self,
        blocks: Optional[List[Block]] = None,
        cycles_total: int = 0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self.blocks: List[Block] = list(blocks) if blocks else [Block("Work", 25.0), Block("Break", 5.0)]
        self.cycles_total = max(0, min(int(cycles_total), MAX_CYCLES))
        self.cycle_number = 1
        self.block_index = 0
        self.state = IDLE
        self._remaining = self.blocks[0].seconds
        self._duration = self._remaining  # length the current run of this block started with
        self._end = 0.0
        self.on_change: List[Callable[[], None]] = []  # structural/state changes (worth saving)
        self.on_event: List[Callable[[Event], None]] = []  # block / sequence completion

    # ------------------------------------------------------------------ queries

    @property
    def current(self) -> Block:
        return self.blocks[self.block_index]

    @property
    def is_running(self) -> bool:
        return self.state == RUNNING

    def remaining(self, now: Optional[float] = None) -> float:
        if self.state == RUNNING:
            now = self._clock() if now is None else now
            return max(0.0, self._end - now)
        return max(0.0, self._remaining)

    @property
    def progress(self) -> float:
        """Fraction (0..1) of the current block that has elapsed."""
        if self.state == FINISHED:
            return 1.0
        return min(1.0, max(0.0, 1.0 - self.remaining() / self._duration))

    def following(self) -> Optional[Tuple[int, int]]:
        """(block_index, cycle_number) that comes after the current block, or None at the end."""
        if self.block_index + 1 < len(self.blocks):
            return self.block_index + 1, self.cycle_number
        if self.cycles_total == 0 or self.cycle_number < self.cycles_total:
            return 0, self.cycle_number + 1
        return None

    @property
    def next_block(self) -> Optional[Block]:
        nxt = self.following()
        return self.blocks[nxt[0]] if nxt else None

    # ------------------------------------------------------------------ control

    def start(self) -> None:
        if self.state == RUNNING:
            return
        if self.state == FINISHED:
            self._reset_position()
        if self._remaining <= 0:
            self._load_current()
        self._end = self._clock() + self._remaining
        self.state = RUNNING
        self._changed()

    def pause(self) -> None:
        if self.state != RUNNING:
            return
        self._remaining = max(0.0, self._end - self._clock())
        self.state = PAUSED
        self._changed()

    def toggle(self) -> None:
        if self.state == RUNNING:
            self.pause()
        else:
            self.start()

    def skip(self) -> None:
        if self.state == FINISHED:
            return
        self._advance(natural=False, start_at=self._clock())
        self._changed()

    def reset(self) -> None:
        self._reset_position()
        self._changed()

    def tick(self, now: Optional[float] = None) -> bool:
        """Advance blocks if the running one has ended. Returns True if anything changed."""
        if self.state != RUNNING:
            return False
        now = self._clock() if now is None else now
        changed = False
        while self.state == RUNNING and now >= self._end:
            overshoot = now - self._end
            start_at = self._end if overshoot < CATCHUP_SECONDS else now
            self._advance(natural=True, start_at=start_at)
            changed = True
        if changed:
            self._changed()
        return changed

    # ------------------------------------------------------------------ editing

    def set_name(self, index: int, name: str) -> bool:
        name = clean_name(name)
        if not name or not 0 <= index < len(self.blocks):
            return False
        if name != self.blocks[index].name:
            self.blocks[index].name = name
            self._changed()
        return True

    def set_minutes(self, index: int, minutes: Any) -> bool:
        if not valid_minutes(minutes) or not 0 <= index < len(self.blocks):
            return False
        block = self.blocks[index]
        if block.minutes == float(minutes):
            return True
        block.minutes = float(minutes)
        # Editing a running/paused block takes effect the next time it starts.
        if index == self.block_index and self.state == IDLE:
            self._load_current()
        self._changed()
        return True

    def set_cycles(self, cycles: Any) -> None:
        try:
            value = int(cycles)
        except (TypeError, ValueError):
            value = 0
        value = max(0, min(value, MAX_CYCLES))
        if value != self.cycles_total:
            self.cycles_total = value
            self._changed()

    def add_block(self, at: Optional[int] = None, name: str = "New block", minutes: float = 25.0) -> Optional[int]:
        """Insert a block and return its index, or None when the sequence is full."""
        if len(self.blocks) >= MAX_BLOCKS:
            return None
        at = len(self.blocks) if at is None else max(0, min(at, len(self.blocks)))
        self.blocks.insert(at, Block(name, float(minutes)))
        if at <= self.block_index and len(self.blocks) > 1:
            self.block_index += 1
        self._changed()
        return at

    def remove_block(self, index: int) -> bool:
        if len(self.blocks) <= 1 or not 0 <= index < len(self.blocks):
            return False
        del self.blocks[index]
        if index < self.block_index:
            self.block_index -= 1
        elif index == self.block_index:
            self.block_index = min(self.block_index, len(self.blocks) - 1)
            # The block we were on is gone: the one that slid into its place starts fresh.
            if self.state == RUNNING:
                self._load_current()
                self._end = self._clock() + self._remaining
            elif self.state in (IDLE, PAUSED):
                self._load_current()
            else:
                self._reset_position()
        self._changed()
        return True

    def move_block(self, index: int, direction: int) -> Optional[int]:
        new = index + direction
        if not (0 <= index < len(self.blocks) and 0 <= new < len(self.blocks)):
            return None
        self.blocks[index], self.blocks[new] = self.blocks[new], self.blocks[index]
        if self.state == IDLE and self.block_index == 0 and self.cycle_number == 1:
            self._load_current()  # nothing started yet: keep pointing at whatever is first now
        elif self.block_index == index:
            self.block_index = new
        elif self.block_index == new:
            self.block_index = index
        self._changed()
        return new

    def load_sequence(self, items: List[Any], cycles: int = 0) -> bool:
        """Replace the whole sequence (preset load). items: [(name, minutes)] or [{"name","minutes"}]."""
        blocks: List[Block] = []
        for item in items:
            if isinstance(item, dict):
                name, minutes = item.get("name"), item.get("minutes")
            else:
                name, minutes = item
            name = clean_name(name)
            if not name or not valid_minutes(minutes):
                return False
            blocks.append(Block(name, float(minutes)))
        if not blocks:
            return False
        self.blocks = blocks
        self.cycles_total = max(0, min(int(cycles), MAX_CYCLES))
        self._reset_position()
        self._changed()
        return True

    # ------------------------------------------------------------------ persistence

    def snapshot(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "block_index": self.block_index,
            "cycle_number": self.cycle_number,
            "remaining": self.remaining(),
            "duration": self._duration,
            "end": self._end if self.state == RUNNING else None,
        }

    def restore(self, data: Any) -> bool:
        """Restore a snapshot(). Anything stale or malformed quietly becomes a fresh idle timer."""
        try:
            state = data["state"]
            index = int(data["block_index"])
            cycle = int(data["cycle_number"])
            remaining = float(data["remaining"])
            duration = float(data.get("duration") or 0)  # absent in older state files
            end = float(data["end"]) if state == RUNNING else 0.0
        except (TypeError, KeyError, ValueError, OverflowError, AttributeError):
            return False
        if state not in (RUNNING, PAUSED) or not 0 <= index < len(self.blocks) or cycle < 1:
            return False
        if not all(math.isfinite(v) for v in (remaining, duration, end)):
            return False
        now = self._clock()
        if state == RUNNING and end <= now:
            return False  # ended while the app was closed: don't resurrect it
        # Everything is validated: only now touch our own state.
        self.block_index = index
        self.cycle_number = cycle
        self._duration = duration if 0 < duration <= MAX_MINUTES * 60 else self.current.seconds
        if state == RUNNING:
            self._end = min(end, now + self._duration)  # guards against a clock that was set back
        else:
            self._remaining = remaining if 0 < remaining <= self._duration else self._duration
        self.state = state
        return True

    # ------------------------------------------------------------------ internals

    def _load_current(self) -> None:
        self._remaining = self._duration = self.current.seconds

    def _reset_position(self) -> None:
        self.state = IDLE
        self.cycle_number = 1
        self.block_index = 0
        self._load_current()
        self._end = 0.0

    def _advance(self, natural: bool, start_at: float) -> None:
        done = self.current
        nxt = self.following()
        if nxt is None:
            self.state = FINISHED
            self._remaining = 0.0
            self._end = 0.0
            self._emit(Event("sequence_complete", done, None, natural, self.cycles_total))
            return
        self.block_index, self.cycle_number = nxt
        self._load_current()
        if self.state == RUNNING:
            self._end = start_at + self._remaining
        if natural:
            self._emit(Event("block_complete", done, self.current, True, self.cycles_total))

    def _changed(self) -> None:
        for fn in list(self.on_change):
            try:
                fn()
            except Exception:  # a broken listener must never corrupt timer state
                log.exception("engine on_change listener failed")

    def _emit(self, event: Event) -> None:
        for fn in list(self.on_event):
            try:
                fn(event)
            except Exception:
                log.exception("engine on_event listener failed")
