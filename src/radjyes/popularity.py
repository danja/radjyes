"""Counts clicks on the page's links, and says how much to favour each track for them."""

import threading
import time
from collections.abc import Mapping

from radjyes.library import Library
from radjyes.station import Station

# However often a track is clicked, count it only once in this time. That is enough for
# real listeners, and limits what anybody can do by clicking over and over.
SECONDS_BETWEEN_CLICKS = 60
# How many clicks more than expected it takes to get half way to the greatest boost.
CLICKS_TO_HALF_WAY = 5


class ClickCounter:
    def __init__(self, library: Library, station: Station):
        self._library = library
        self._station = station
        self._lock = threading.Lock()
        self._counted: dict[str, float] = {}

    def click(self, id: str) -> bool:
        """Record a click on a track. False if it isn't one that the page shows."""
        heard = self._station.find(id)
        if heard is None:
            return False
        now = time.monotonic()
        with self._lock:
            recent = {
                id: at for id, at in self._counted.items() if now - at < SECONDS_BETWEEN_CLICKS
            }
            first = id not in recent
            self._counted = {id: now, **recent}
        if first:
            self._library.record_click(heard.track, heard.start, heard.elapsed)
        return True


def boosts(counts: Mapping[str, tuple[int, int]], most: float) -> dict[str, float]:
    """How many times likelier than usual each track should be, from 1 up to `most`.

    counts: the plays and clicks of each track. What matters is having more clicks than
    is usual for that many plays, or tracks would gain from just being played a lot.
    """
    plays = sum(played for played, _ in counts.values())
    clicks = sum(clicked for _, clicked in counts.values())
    usual = clicks / plays if plays else 0
    result = {}
    for id, (played, clicked) in counts.items():
        extra = max(0, clicked - usual * played)
        result[id] = 1 + (most - 1) * extra / (extra + CLICKS_TO_HALF_WAY)
    return result
