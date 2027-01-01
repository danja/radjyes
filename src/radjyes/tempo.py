"""How fast a track is played, when that changes along the way."""

from dataclasses import dataclass

EASE_STEP_SECONDS = 0.25


@dataclass(frozen=True)
class TempoCurve:
    """Steps of (time, rate), the first at 0. A rate of 1.05 is 5% faster.

    Times are in the track's own time, from wherever it starts being played.
    """

    steps: tuple[tuple[float, float], ...]

    @classmethod
    def steady(cls, rate: float = 1) -> "TempoCurve":
        return cls(((0, rate),))

    @classmethod
    def easing(cls, rate: float, start: float, seconds: float) -> "TempoCurve":
        """From `rate` to normal speed, in steps too small to notice."""
        count = max(1, round(seconds / EASE_STEP_SECONDS))
        ramp = (
            (start + seconds * i / count, rate + (1 - rate) * (i + 1) / count)
            for i in range(count)
        )
        return cls(((0, rate), *ramp))

    @property
    def first_rate(self) -> float:
        return self.steps[0][1]

    @property
    def last_rate(self) -> float:
        return self.steps[-1][1]

    def heard_at(self, time: float) -> float:
        """How long after starting to play a moment in the track is heard."""
        heard = 0.0
        ends = [step[0] for step in self.steps[1:]] + [float("inf")]
        for (start, rate), end in zip(self.steps, ends):
            if time <= start:
                break
            heard += (min(time, end) - start) / rate
        return heard
