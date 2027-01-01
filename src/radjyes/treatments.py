"""Ways to alter the sound of a snippet, done by ffmpeg as it is decoded."""

from enum import Enum

from radjyes.audio import LIMITER, SAMPLE_RATE

STUTTERS = 4  # an even number, as each lasts half a beat
STUTTER_SECONDS = 0.25  # for tracks without a beat
ECHO_SECONDS = 0.35


class Treatment(Enum):
    REVERSED = "reversed"
    HALF_SPEED = "at half speed"  # and an octave down, like a tape
    STUTTER = "stuttering"
    ECHO = "with echo"

    @property
    def speed(self) -> float:
        return 0.5 if self is Treatment.HALF_SPEED else 1

    @property
    def keeps_beat(self) -> bool:
        """Whether the beats are still where they were, or whole beats away."""
        return self in (Treatment.STUTTER, Treatment.ECHO)

    def filters(self, beat_seconds: float | None) -> list[str]:
        """beat_seconds: the time between beats as heard, if there are any."""
        resample = f"aresample={SAMPLE_RATE}"
        match self:
            case Treatment.REVERSED:
                return ["areverse"]
            case Treatment.HALF_SPEED:
                return [resample, f"asetrate={SAMPLE_RATE // 2}", resample]
            case Treatment.STUTTER:
                # The opening half beat over and over, and then the rest.
                length = beat_seconds / 2 if beat_seconds else STUTTER_SECONDS
                size = round(length * SAMPLE_RATE)
                return [resample, f"aloop=loop={STUTTERS}:size={size}:start=0"]
            case Treatment.ECHO:
                delay = (beat_seconds * 0.75 if beat_seconds else ECHO_SECONDS) * 1000
                return [f"aecho=1:1:{delay:.1f}|{delay * 2:.1f}:0.5|0.25", LIMITER]
