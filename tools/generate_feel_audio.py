"""Render Starstride's movement feedback cues with the shared Vorbis encoder."""

import math
import sys

sys.dont_write_bytecode = True
from generate_audio import bell, render, smooth, sweep


def drift_tire_scrape(t, air):
    carve = smooth(t / .026) * smooth((.38 - t) / .15)
    flutter = .82 + .18 * sweep(t, 34, -40)
    return carve * flutter * (2 * air + .18 * sweep(t, 1380, -1850))


def wall_scrape(t, air):
    sparks = sum(bell(t - onset, hz, 48) for onset, hz in (
        (.004, 2617), (.049, 3551), (.113, 2939), (.171, 4127),
    ))
    graze = math.exp(-12 * t) * (1.4 * air + .35 * sweep(t, 1740, 1720))
    return graze + .52 * sparks


def wall_slam(t, air):
    body = math.exp(-14 * t) * sweep(t, 97, -175)
    snap = math.exp(-57 * t) * (1.8 * air + .6 * sweep(t, 305, -1100))
    return body + snap


def rail_chain(t, air):
    notes = ((0, 659), (.05, 831), (.10, 988), (.16, 1319))
    chord = sum(bell(t - onset, hz, 10) for onset, hz in notes)
    return chord + .20 * bell(t - .166, 2637, 14) + .08 * air * math.exp(-13 * t)


def align_ready(t, air):
    glow = bell(t, 392, 14) + .5 * bell(t - .022, 587, 17)
    return glow + .16 * bell(t - .04, 784, 18) + .09 * air * math.exp(-15 * t)


if __name__ == "__main__":
    for cue, duration in ((drift_tire_scrape, .38), (wall_scrape, .32),
                          (wall_slam, .34), (rail_chain, .42), (align_ready, .24)):
        render(cue.__name__, duration, cue)
