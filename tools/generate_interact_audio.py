"""Render Starstride's interactive scenery with the shared Vorbis encoder."""

import math

from generate_audio import TAU, bell, render, smooth, sweep


def cannon_charge(t, air):
    phase = TAU * (83*t + 180*t*t + 105*t**3)
    turbine = math.sin(phase) + .34*math.sin(2*phase) + .15*math.sin(4*phase)
    return (.22 + .65*t)*turbine + .38*(.67 + .33*sweep(t, 7))*sweep(t, 49, 16) + .15*t*air


def cannon_fire(t, air):
    phase = TAU * (52*t + 6*(1 - math.exp(-22*t)))
    boom = math.exp(-7*t)*(math.sin(phase) + .22*math.sin(2*phase))
    return boom + 1.3*air*math.exp(-37*t) + .38*bell(t-.07, 659) + .28*bell(t-.11, 988) + .2*bell(t-.15, 1319)


def garage_door(t, air):
    roll = (.6 + .4*sweep(t, 24, -10))*(sweep(t, 63) + .35*sweep(t, 127) + .8*air)
    release = max(0, t-.53)
    return .63*roll*smooth((.62-t)/.12) + smooth(release/.016)*math.exp(-12*release)*(2.8*air + .2*sweep(release, 490, -950))


def switch_chime(t, _air):
    # Rolled Cmaj9, with the ninth ringing over the preceding notes.
    return sum(bell(t-i*.037, hz, 11) for i, hz in enumerate((523.25, 659.25, 784, 987.77, 1174.66)))


def bridge_extend(t, air):
    shimmer = sweep(t, 350, 1180) + .42*sweep(t, 704, 2360) + .16*sweep(t, 1056, 3540)
    field = smooth(t/.14)*smooth((.78-t)/.16)*(.64 + .18*sweep(t, 17))
    return field*(shimmer + .25*air) + .85*bell(t-.75, 880, 15) + .44*bell(t-.76, 1320, 17)


def wall_shatter(t, air):
    impact = math.exp(-35*t)*(2.7*air + sweep(t, 170, -700) + .3*sweep(t, 1603))
    for offset, weight, hz in ((.043, .8, 731), (.112, .57, 442), (.197, .4, 318), (.31, .24, 237)):
        age = t-offset
        if age > 0:
            impact += weight*smooth(age/.002)*math.exp(-33*age)*(2.1*air + .5*sweep(age, hz, -530))
    return impact + .18*bell(t-.34, 1047) + .18*bell(t-.42, 1568)


def sky_ring_pass(t, air):
    gust = math.exp(-((t-.1)/.078)**2)*(2*air + .2*sweep(t, 1230, -2100))
    return gust + sum(.55*bell(t-.06-i*.048, hz, 14) for i, hz in enumerate((784, 988, 1175, 1568)))


def geyser_whoosh(t, air):
    envelope = smooth(t/.085)*smooth((.9-t)/.43)
    phase = TAU*(220*t + 370*t*t)
    return envelope*(1.6*air + (.19 + .42*air)*math.sin(phase + .34*sweep(t, 9)))


if __name__ == "__main__":
    for cue, duration in (
        (cannon_charge, .9), (cannon_fire, .75), (garage_door, .85),
        (switch_chime, .45), (bridge_extend, 1.), (wall_shatter, .7),
        (sky_ring_pass, .5), (geyser_whoosh, .9),
    ):
        render(cue.__name__, duration, cue)
