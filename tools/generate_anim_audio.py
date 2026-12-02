"""Render Starstride's animation feedback cues with the shared Vorbis encoder."""

import math

from generate_audio import TAU, bell, render, smooth, sweep


def perfect_landing(t, air):
    touchdown = math.exp(-23 * t) * (1.3 * air + .38 * sweep(t, 150, -420))
    chord = sum(bell(t - onset, hz, 9) for onset, hz in (
        (.042, 784), (.061, 988), (.080, 1175), (.136, 1568),
    ))
    return touchdown + .52 * chord + .22 * bell(t - .208, 2349, 15)


def hard_bonk(t, air):
    thud = math.exp(-33 * t) * (sweep(t, 172, -1200) + .4 * air)
    age = max(0, t - .036)
    wobble = math.sin(TAU * (219 * age - 130 * age**2)
                      + 3.8 * math.exp(-9 * age) * sweep(age, 13))
    return thud + .66 * smooth(age / .009) * math.exp(-10 * age) * wobble


def wing_flap(t, air):
    stroke = smooth(t / .055) * math.exp(-13 * max(0, t - .055))
    feathers = 1 + .19 * sweep(t, 24, -48)
    puff = math.exp(-19 * max(0, t - .04)) * sweep(t, 164, -320)
    return stroke * (1.7 * air * feathers + .28 * puff)


def crackle(t, air, onsets):
    burst = sum(math.exp(-240 * (t - start)) * smooth((t - start) / .001)
                for start in onsets if 0 <= t - start < .028)
    return burst * (air + .25 * sweep(t, 3250, 1100))


def charge_hum(t, air):
    coil = sweep(t, 103, 165) + .38 * sweep(t, 206, 330) + .17 * sweep(t, 412, 660)
    hum = smooth(t / .13) * (.62 + .27 * t + .08 * sweep(t, 15, 22)) * coil
    return hum + .19 * crackle(t, air, (.14, .287, .406, .427, .535, .609))


def rail_spark(t, air):
    scrape = smooth(t / .018) * smooth((.45 - t) / .14)
    ring = sweep(t, 719, 167) + .44 * sweep(t, 1507, 261) + .17 * sweep(t, 2291, 310)
    shimmer = (.34 + .08 * sweep(t, 43)) * ring
    return scrape * (shimmer + .42 * air) + crackle(t, air, (.018, .082, .099, .194, .301, .336))


if __name__ == "__main__":
    for cue, duration in ((perfect_landing, .55), (hard_bonk, .40), (wing_flap, .30),
                          (charge_hum, .70), (rail_spark, .45)):
        render(cue.__name__, duration, cue)
