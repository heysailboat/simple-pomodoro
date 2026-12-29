"""Pure layout helpers (no AppKit), so they can be unit-tested anywhere."""

from __future__ import annotations

from typing import List, Tuple


def strip_layout(durations: List[float], width: float, gap: float = 3.0, min_w: float = 8.0) -> List[Tuple[float, float]]:
    """Segment (x, width) pairs for the sequence strip.

    Widths are proportional to block durations, but never narrower than ``min_w``
    (so a 1-minute block next to a 50-minute one stays visible). The segments plus
    gaps always fill ``width`` exactly. With absurdly many blocks the gap shrinks and
    widths become equal rather than overflowing.
    """
    n = len(durations)
    if n == 0:
        return []
    if n > 1:
        gap = min(gap, 0.5 * width / (n - 1))  # gaps may use at most half the strip
    avail = max(0.0, width - gap * (n - 1))
    if n * min_w > avail:
        widths = [avail / n] * n
    else:
        weights = [max(d, 1e-9) for d in durations]
        widths = [0.0] * n
        fixed = set()
        pool = avail
        while True:
            free = [i for i in range(n) if i not in fixed]
            total = sum(weights[i] for i in free)
            too_small = [i for i in free if weights[i] / total * pool < min_w]
            if not too_small:
                for i in free:
                    widths[i] = weights[i] / total * pool
                break
            for i in too_small:
                fixed.add(i)
                widths[i] = min_w
                pool -= min_w
    out: List[Tuple[float, float]] = []
    x = 0.0
    for w in widths:
        out.append((x, w))
        x += w + gap
    return out
