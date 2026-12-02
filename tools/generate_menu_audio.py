"""Render Starstride's menu and countdown cues with the shared Vorbis encoder."""

import math
import sys

sys.dont_write_bytecode = True
from generate_audio import bell, render, sweep


def menu_move(t, air):
    return math.exp(-34 * t) * (sweep(t, 980, 3600) + .18 * sweep(t, 1960, 7200))


def menu_confirm(t, air):
    return bell(t, 784, 26) + bell(t - .052, 1175, 22) + bell(t - .105, 1568, 18)


def countdown_beep(t, air):
    tone = sweep(t, 523.25) + .24 * sweep(t, 1569.75)
    return math.exp(-8 * t) * tone + .25 * math.exp(-48 * t) * sweep(t, 170, -620)


def countdown_go(t, air):
    chord = bell(t, 523.25, 8) + .78 * bell(t - .014, 659.25, 8)
    chord += .85 * bell(t - .028, 784, 8) + .65 * bell(t - .070, 1046.5, 9)
    return chord + .45 * math.exp(-14 * t) * sweep(t, 131, 280)


if __name__ == "__main__":
    for cue, duration in ((menu_move, .10), (menu_confirm, .26),
                          (countdown_beep, .20), (countdown_go, .42)):
        render(cue.__name__, duration, cue)
