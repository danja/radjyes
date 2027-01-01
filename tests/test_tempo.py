import pytest

from radjyes.tempo import TempoCurve


def test_steady_tempo_scales_time():
    assert TempoCurve.steady().heard_at(10) == 10
    assert TempoCurve.steady(1.25).heard_at(10) == 8


def test_easing_ends_at_normal_speed():
    curve = TempoCurve.easing(0.9, start=4, seconds=20)
    assert (curve.first_rate, curve.last_rate) == (0.9, 1)
    assert curve.heard_at(3) == pytest.approx(3 / 0.9)
    assert curve.heard_at(50) - curve.heard_at(30) == pytest.approx(20)
    # Averaging about 0.95 in between.
    assert curve.heard_at(24) - curve.heard_at(4) == pytest.approx(20 / 0.95, rel=0.005)
