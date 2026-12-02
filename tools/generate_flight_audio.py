"""Render Starstride's flight and overdrive cues with the shared Vorbis encoder."""

from generate_audio import bell, render, smooth, sweep


def glide_wind(t, air):
    gust = smooth(t / .12) * smooth((.75 - t) / .28)
    flutter = .85 + .15 * sweep(t, 4, 3)
    shimmer = sweep(t, 1046.5, 70) + .5 * sweep(t, 1569.75, 105)
    return gust * flutter * (1.8 * air + .12 * smooth(t / .25) * shimmer)


def stall_warning(t, _air):
    signal = 0
    for onset, hz, length in ((0, 1175, .16), (.19, 932, .26)):
        age = t - onset
        if 0 <= age < length:
            pulse = smooth(age / .005) * smooth((length - age) / .045)
            signal += pulse * (sweep(age, hz, -1050) + .46 * sweep(age, hz * 1.25, -1312.5))
    return signal


def speed_overdrive(t, air):
    thrust = smooth(t / .035) * smooth((.38 - t) / .21)
    turbine = sweep(t, 145, 1600) + .32 * sweep(t, 435, 4800)
    chime = sum(bell(t - onset, hz, 10) for onset, hz in
                ((.095, 784), (.14, 988), (.18, 1175), (.23, 1568)))
    return thrust * (.46 * turbine + 1.55 * air) + .72 * chime


if __name__ == "__main__":
    for cue, duration in ((glide_wind, .75), (stall_warning, .45), (speed_overdrive, .60)):
        render(cue.__name__, duration, cue)
