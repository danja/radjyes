"""Effects for getting from one track to the next.

Each works on the end of the outgoing track and the start of the incoming one, as
arrays of stereo samples. What it makes of the outgoing one can go on for longer than
there was, to ring out over whatever plays next.
"""

import random
from enum import Enum

import numpy as np

from radjyes.audio import CHANNELS, SAMPLE_RATE

DEFAULT_BEAT = 0.5  # seconds, where neither track has one
EDGE_SECONDS = 0.003  # softens the edges of slices, so that they don't click

ECHO_BEATS = 0.75  # between repeats: a dotted quaver, as dub would have it
ECHO_FEEDBACK = 0.7
ECHO_REPEATS = 11
SAG = 0.96  # how fast the tape runs on each repeat, when it sags

FREEZE_SECONDS = 6
BASS_HZ = 180
ROLL_BEATS = (0.5, 0.5, 0.25, 0.25, 0.125, 0.125, 0.125, 0.125)

WINDOW = 4096
HOP = WINDOW // 4


class Transition(Enum):
    DUB_ECHO = "dub echo"
    FILTER = "filter sweep"
    BASS_SWAP = "bass swap"
    TAPE_STOP = "tape stop"
    BACKSPIN = "backspin"
    LOOP_ROLL = "loop roll"
    CHOP = "chops"
    FREEZE = "freeze"
    SCRATCH = "scratch"
    ROLL_ECHO = "loop roll into dub echo"
    STOP_ECHO = "tape stop into dub echo"
    SPIN_ECHO = "backspin into dub echo"

    @property
    def blends(self) -> bool:
        """Whether it needs time with both tracks playing, rather than a cut."""
        return self in (
            Transition.FILTER, Transition.BASS_SWAP, Transition.CHOP, Transition.SCRATCH
        )

    def apply(
        self, outgoing: np.ndarray, incoming: np.ndarray, beat: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Returns new versions of both, with their levels changing as they should.

        outgoing: ends where the two stop overlapping. The result may be longer.
        incoming: just the overlap.
        beat: in seconds.
        """
        return _EFFECTS[self](outgoing, incoming, beat)


def plain(outgoing: np.ndarray, incoming: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fade between them at constant power, so that the level doesn't dip."""
    fade = len(incoming)
    angle = np.linspace(0, np.pi / 2, fade, dtype=np.float32)[:, np.newaxis]
    outgoing = outgoing.copy()
    outgoing[len(outgoing) - fade :] *= np.cos(angle)
    return outgoing, incoming * np.sin(angle)


def soft_clip(samples: np.ndarray, knee: float = 0.85) -> np.ndarray:
    """Round off anything near full scale, and leave the rest alone."""
    over = np.abs(samples) - knee
    room = 1 - knee
    rounded = np.sign(samples) * (knee + room * np.tanh(over / room))
    return np.where(over > 0, rounded, samples).astype(np.float32)


# The effects


def _dub_echo(outgoing, incoming, beat):
    """The last beat goes round a tape loop, duller and more unsteady each time."""
    join = len(outgoing) - len(incoming)
    thrown = min(_frames(beat), join)
    repeat = _soften(outgoing[join - thrown : join], 4 * EDGE_SECONDS)
    dry, incoming = plain(outgoing, incoming)
    speed = random.choice((1, 1, SAG))
    echoes = []
    for count in range(1, ECHO_REPEATS + 1):
        repeat = _wobble(repeat, speed)
        repeat = np.tanh(1.5 * _band(repeat, 120 + 15 * count, 5000 * 0.85**count)) / 1.5
        echoes.append((count * _frames(ECHO_BEATS * beat), repeat * ECHO_FEEDBACK**count))
    wet = np.zeros((join - thrown + max(at + len(e) for at, e in echoes), CHANNELS), np.float32)
    for at, echo in echoes:
        at += join - thrown
        wet[at : at + len(echo)] += echo
    wet[: len(dry)] += dry
    return wet, incoming


def _filter(outgoing, incoming, beat):
    """One is filtered away as the other emerges from the opposite end."""
    fade = len(incoming)
    lead = min(_frames(2 * beat), len(outgoing) - fade)  # gets going before the other
    at = len(outgoing) - fade - lead
    swept = outgoing.copy()
    if random.random() < 0.5:
        swept[at:] = _into(outgoing[at:], _sweep(outgoing[at:], 30, 7000, high_pass=True))
        opening = _sweep(incoming, 150, 18_000, high_pass=False)
    else:
        swept[at:] = _into(outgoing[at:], _sweep(outgoing[at:], 18_000, 120, high_pass=False))
        opening = _sweep(incoming, 6000, 25, high_pass=True)
    swept, _ = plain(swept, incoming)
    # Back to the untouched sound by the end.
    opening = _into(opening, incoming, 0.25, at_end=True)
    return swept, plain(outgoing, opening)[1]


def _bass_swap(outgoing, incoming, beat):
    """Only one of them has any bass at a time. It changes over on a beat."""
    fade = len(incoming)
    swap = min(round(fade / 2 / _frames(beat)) * _frames(beat), fade) or fade // 2
    swapped = _steps([1, 0], [swap, fade - swap])
    low_out, low_in = (_band(x, 0, BASS_HZ) for x in (outgoing[-fade:], incoming))
    highs, high_in = plain(outgoing[-fade:] - low_out, incoming - low_in)
    start = outgoing[: len(outgoing) - fade]
    return np.concatenate([start, highs + low_out * swapped]), high_in + low_in * (1 - swapped)


def _tape_stop(outgoing, incoming, beat):
    """It grinds to a halt, just in time for the next one."""
    join = len(outgoing) - len(incoming)
    length = min(_frames(2 * beat), join)
    time = np.arange(length)
    where = join - length + time - time**2 / (2 * max(length, 1))
    level = np.minimum(1, 4 * (1 - time / max(length, 1)))
    stopping = _read(outgoing, where) * level[:, np.newaxis]
    _, incoming = plain(outgoing, incoming)
    return _pad(np.concatenate([outgoing[: join - length], stopping]), len(outgoing)), incoming


def _backspin(outgoing, incoming, beat):
    """The record is pulled back, fast at first."""
    join = len(outgoing) - len(incoming)
    length = min(_frames(1.5 * beat), join // 2)
    progress = np.arange(length) / max(length, 1)
    speed = 4 * (1 - progress) ** 1.5 + 0.3
    where = np.maximum(join - length - np.cumsum(speed), 0)
    level = np.minimum(1, 3 * (1 - progress))[:, np.newaxis]
    spinning = _soften(_read(outgoing, where), EDGE_SECONDS) * level
    before = outgoing[: join - length].copy()
    before[-_edge(before) :] *= _ramp(_edge(before))[::-1]
    _, incoming = plain(outgoing, incoming)
    return _pad(np.concatenate([before, spinning]), len(outgoing)), incoming


def _loop_roll(outgoing, incoming, beat):
    """The same scrap repeated, shorter and shorter, and thinner too."""
    join = len(outgoing) - len(incoming)
    lengths = [_frames(beats * beat) for beats in ROLL_BEATS]
    length = sum(lengths)
    if length > join:
        return plain(outgoing, incoming)
    scrap = outgoing[join - length :]
    roll = np.concatenate([_soften(scrap[:n], EDGE_SECONDS) for n in lengths])
    roll = _into(roll, _sweep(roll, 30, 1500, high_pass=True))
    before = outgoing[: join - length].copy()
    before[-_edge(before) :] *= _ramp(_edge(before))[::-1]
    _, incoming = plain(outgoing, incoming)
    return _pad(np.concatenate([before, roll]), len(outgoing)), incoming


def _chop(outgoing, incoming, beat):
    """The crossfader thrown from side to side, and more to the new one as it goes."""
    fade = len(incoming)
    slot = _frames(beat / 2)
    count = -(-fade // slot)
    sides = [float(random.random() < (i + 0.5) / count) for i in range(count)]
    sides[0], sides[-1] = 0.0, 1.0
    gate = _steps(sides, [slot] * count)[:fade]
    chopped = outgoing.copy()
    chopped[len(outgoing) - fade :] *= 1 - gate
    return chopped, incoming * gate


def _freeze(outgoing, incoming, beat):
    """The last moment hangs in the air, and dissolves."""
    join = len(outgoing) - len(incoming)
    recent = outgoing[max(0, join - max(_frames(beat), WINDOW)) : join]
    dry, incoming = plain(outgoing, incoming)
    if len(recent) < WINDOW:
        return dry, incoming
    window = np.hanning(WINDOW)[:, np.newaxis]
    starts = range(0, len(recent) - WINDOW + 1, HOP)
    loudest = max(starts, key=lambda i: np.square(recent[i : i + WINDOW]).sum())
    moment = recent[loudest : loudest + WINDOW]
    spectrum = np.abs(np.fft.rfft(moment * window, axis=0))
    # The same spectrum for ever, but never the same wave.
    rng = np.random.default_rng(random.getrandbits(32))
    length = _frames(FREEZE_SECONDS)
    drone = np.zeros((length + WINDOW, CHANNELS))
    for at in range(0, length, HOP):
        phases = np.exp(2j * np.pi * rng.random(spectrum.shape))
        drone[at : at + WINDOW] += np.fft.irfft(spectrum * phases, axis=0) * window
    loudness = np.sqrt(np.square(moment).mean() / max(np.square(drone).mean(), 1e-12))
    time = np.linspace(0, 1, len(drone))[:, np.newaxis]
    drone *= 0.7 * loudness * np.minimum(time * 20, 1) * (1 - time) ** 2
    start = max(0, join - WINDOW)  # it swells as the music goes
    frozen = _pad(dry, max(len(dry), start + len(drone)))
    frozen[start : start + len(drone)] += drone
    return frozen.astype(np.float32), incoming


def _scratch(outgoing, incoming, beat):
    """The new record is worked back and forth under the needle, and then let go."""
    fade = len(incoming)
    release = min(max(1, round(fade * 0.6 / _frames(beat))) * _frames(beat), fade)
    time = np.arange(release)
    # Two strokes to a beat, of varying reach, each starting from the same spot.
    strokes = 2 * np.pi * time / _frames(beat / 2)
    reaches = np.array([random.uniform(0.15, 0.4) for _ in range(release)[:: _frames(beat / 2)]])
    reach = reaches[np.minimum(time // _frames(beat / 2), len(reaches) - 1)] * _frames(beat)
    scratched = _read(incoming, reach * (1 - np.cos(strokes)) / 2)
    scratched *= np.minimum(1, 4 * np.abs(np.sin(strokes)))[:, np.newaxis] * 0.8
    worked = incoming.copy()
    worked[:release] = scratched
    worked[release : release + _frames(EDGE_SECONDS)] *= _ramp(
        len(worked[release : release + _frames(EDGE_SECONDS)])
    )
    under = outgoing.copy()
    after = under[len(outgoing) - fade + release :]
    gone = min(_frames(beat), len(after))
    after[:gone] *= _ramp(gone)[::-1]
    after[gone:] = 0
    return under, worked


def _into_echo(effect):
    """Whatever the effect leaves at the end goes round the tape loop."""

    def both(outgoing, incoming, beat):
        return _dub_echo(effect(outgoing, incoming, beat)[0], incoming, beat)

    return both


_EFFECTS = {
    Transition.DUB_ECHO: _dub_echo,
    Transition.FILTER: _filter,
    Transition.BASS_SWAP: _bass_swap,
    Transition.TAPE_STOP: _tape_stop,
    Transition.BACKSPIN: _backspin,
    Transition.LOOP_ROLL: _loop_roll,
    Transition.CHOP: _chop,
    Transition.FREEZE: _freeze,
    Transition.SCRATCH: _scratch,
    Transition.ROLL_ECHO: _into_echo(_loop_roll),
    Transition.STOP_ECHO: _into_echo(_tape_stop),
    Transition.SPIN_ECHO: _into_echo(_backspin),
}


# What they are made of


def _frames(seconds: float) -> int:
    return max(1, round(seconds * SAMPLE_RATE))


def _ramp(length: int) -> np.ndarray:
    return np.linspace(0, 1, length, dtype=np.float32)[:, np.newaxis]


def _edge(sound: np.ndarray, seconds: float = EDGE_SECONDS) -> int:
    return min(_frames(seconds), max(1, len(sound) // 2))


def _soften(sound: np.ndarray, seconds: float) -> np.ndarray:
    sound = sound.copy()
    if len(sound) > 1:
        edge = _edge(sound, seconds)
        sound[:edge] *= _ramp(edge)
        sound[-edge:] *= _ramp(edge)[::-1]
    return sound


def _pad(sound: np.ndarray, length: int) -> np.ndarray:
    return np.concatenate([sound, np.zeros((max(0, length - len(sound)), CHANNELS), np.float32)])


def _steps(levels: list[float], lengths: list[int]) -> np.ndarray:
    """Levels that change quickly, but without a click."""
    steps = np.repeat(np.array(levels, np.float32), lengths)
    edge = _frames(EDGE_SECONDS)
    padded = np.pad(steps, (edge, edge), mode="edge")
    smooth = np.convolve(padded, np.ones(edge, np.float32) / edge, mode="same")
    return smooth[edge : edge + len(steps), np.newaxis]


def _into(
    first: np.ndarray, second: np.ndarray, share: float = 0.1, at_end: bool = False
) -> np.ndarray:
    """Go from one version of a sound to another, over a share of it at either end."""
    mix = np.ones((len(first), 1), np.float32)
    length = max(1, int(len(first) * share))
    if at_end:
        mix[:] = 0
        mix[len(mix) - length :] = _ramp(length)
    else:
        mix[:length] = _ramp(length)
    return first * (1 - mix) + second * mix


def _read(sound: np.ndarray, where: np.ndarray) -> np.ndarray:
    """A sound at any positions, as if moving a tape over the head."""
    frames = np.arange(len(sound))
    channels = [np.interp(where, frames, sound[:, c]) for c in range(CHANNELS)]
    return np.stack(channels, axis=1).astype(np.float32)


def _wobble(sound: np.ndarray, speed: float) -> np.ndarray:
    time = np.arange(int(len(sound) / speed))
    turn = 2 * np.pi * (time / SAMPLE_RATE * random.uniform(1, 3) + random.random())
    return _read(sound, time * speed + 0.0006 * SAMPLE_RATE * np.sin(turn))


def _band(sound: np.ndarray, low: float, high: float) -> np.ndarray:
    """Only what lies between two frequencies, give or take."""
    size = len(sound) + WINDOW  # room for the ends not to run into each other
    hz = np.fft.rfftfreq(size, 1 / SAMPLE_RATE)
    gain = 1 / np.sqrt(1 + (hz / high) ** 4)
    if low:
        gain *= (hz / low) ** 2 / np.sqrt(1 + (hz / low) ** 4)
    spectrum = np.fft.rfft(sound, size, axis=0) * gain[:, np.newaxis]
    return np.fft.irfft(spectrum, size, axis=0)[: len(sound)].astype(np.float32)


def _sweep(
    sound: np.ndarray, start_hz: float, end_hz: float, high_pass: bool, resonance: float = 1.6
) -> np.ndarray:
    """A filter whose cutoff moves evenly, as we hear it, from one place to another."""
    padded = np.pad(sound, ((WINDOW, 2 * WINDOW), (0, 0)))
    starts = np.arange(0, len(sound) + WINDOW, HOP)
    # How far along the sound the middle of each window is.
    progress = np.clip((starts - WINDOW / 2) / max(len(sound), 1), 0, 1)
    cutoff = start_hz * (end_hz / start_hz) ** progress
    ratio = np.fft.rfftfreq(WINDOW, 1 / SAMPLE_RATE) / cutoff[:, np.newaxis]
    gain = 1 / np.sqrt((1 - ratio**2) ** 2 + (ratio / resonance) ** 2)
    if high_pass:
        gain *= ratio**2
    window = np.sqrt(np.hanning(WINDOW + 1)[:-1])[:, np.newaxis]
    swept = np.zeros(padded.shape)
    for start, gains in zip(starts, gain):
        spectrum = np.fft.rfft(padded[start : start + WINDOW] * window, axis=0)
        spectrum *= gains[:, np.newaxis]
        swept[start : start + WINDOW] += np.fft.irfft(spectrum, axis=0) * window
    return (swept[WINDOW : WINDOW + len(sound)] / 2).astype(np.float32)
