"""Render Starstride's original arcade cues with deterministic mono synthesis."""

import math
from pathlib import Path
import random
import struct
import subprocess
import tempfile
import wave

RATE = 44100
TAU = math.tau
OUTPUT = Path(__file__).resolve().parents[1] / "assets" / "audio"


def sweep(t, hz, slope=0):
    return math.sin(TAU * t * (hz + 0.5 * slope * t))


def smooth(x):
    x = min(1, max(0, x))
    return x * x * (3 - 2 * x)


def bell(t, hz, decay=12):
    if t <= 0:
        return 0
    return smooth(t / .006) * math.exp(-decay * t) * (
        sweep(t, hz) + .28 * sweep(t, hz * 2.01) + .12 * sweep(t, hz * 3)
    )


def render(name, duration, sample, loop=False):
    rng = random.Random(73)
    air = 0
    frames = []
    for i in range(round(duration * RATE)):
        t = i / RATE
        air += .24 * (rng.uniform(-1, 1) - air)
        frames.append(sample(t, air))

    # Remove the weighted mean while retaining silence at both transient edges.
    # The rail uses whole cycles and crosses zero at the loop boundary.
    weights = [1] * len(frames) if loop else [
        smooth(i / (RATE * .004)) * smooth((len(frames) - 1 - i) / (RATE * .025))
        for i in range(len(frames))
    ]
    mean = sum(x * w for x, w in zip(frames, weights)) / sum(weights)
    frames = [(x - mean) * w for x, w in zip(frames, weights)]
    gain = 24500 / max(map(abs, frames))
    with tempfile.TemporaryDirectory() as temp:
        wav = Path(temp) / "cue.wav"
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((1, 2, RATE, 0, "NONE", ""))
            stream.writeframes(b"".join(struct.pack("<h", round(x * gain)) for x in frames))
        subprocess.run([
            "/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(wav),
            "-map_metadata", "-1", "-c:a", "libvorbis", "-q:a", "3",
            str(OUTPUT / (name + ".ogg")),
        ], check=True)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    render("boost_release", .45, lambda t, n:
           (1 - t / .45) * (.55 * sweep(t, 95, 1950) + n)
           + .48 * bell(t - .16, 1175) + .32 * bell(t - .21, 1760))
    render("boost_pad", .35, lambda t, n:
           bell(t, 440, 20) + .6 * bell(t, 659, 20)
           + bell(t - .10, 587) + .7 * bell(t - .10, 880))
    render("ramp_launch", .40, lambda t, n:
           math.exp(-5 * t) * math.sin(TAU * (170*t + 1150*t*t)
                                        + .9 * math.sin(TAU * 16*t)) + .25 * bell(t - .21, 988))
    render("rail_grind", .60, lambda t, n:
           (.7 + .16 * sweep(t, 35)) * sweep(t, 185)
           + .26 * sweep(t, 555) + .16 * sweep(t, 1385) * (.6 + .4 * sweep(t, 75)), loop=True)
    render("quick_spin", .30, lambda t, n:
           math.sin(math.pi*t/.30)**2 * (1.9*n + .32*sweep(t, 1180, -3300))
           * (.65 + .35*sweep(t, 10)))
    render("box_break", .32, lambda t, n:
           math.exp(-24*t) * (2*n + sweep(t, 190, -490))
           + .31*bell(t-.027, 2040, 22) + .2*bell(t-.061, 1520, 18)
           + .6*bell(t-.085, 420, 20))
    render("patch_pickup", .25, lambda t, n: bell(t, 784, 20) + bell(t-.077, 1047, 14))
    render("curse_patch", .35, lambda t, n:
           math.exp(-5*t) * math.sin(TAU * (460*t - 470*t*t) + 2*sweep(t, 11)))
    render("ability_pickup", .40, lambda t, n:
           bell(t, 523, 16) + bell(t-.085, 659, 15) + bell(t-.17, 784, 10)
           + .32*bell(t-.215, 1568))
    render("ability_cast", .30, lambda t, n:
           math.exp(-14*t) * (math.sin(TAU*(1210*t-1650*t*t) + 2.8*sweep(t, 193)) + .65*n)
           + .3*bell(t-.052, 1661, 20))
    render("machine_swap", .42, lambda t, n:
           math.exp(-10*t) * (sweep(t, 90, 350) + .4*sweep(t, 183))
           + .7*bell(t-.13, 280, 45) + .65*bell(t-.18, 831))
    render("event_alert", .65, lambda t, n:
           bell(t, 466, 11) + .5*bell(t, 698, 11) + bell(t-.19, 466, 12)
           + bell(t-.38, 622, 8) + .5*bell(t-.38, 932, 8))
    render("lap_chime", .50, lambda t, n:
           bell(t, 988, 9) + .4*bell(t, 1480, 13) + bell(t-.155, 1319, 7)
           + .24*bell(t-.155, 2637, 12))
    render("landing_thud", .20, lambda t, n:
           math.exp(-22*t) * (sweep(t, 148, -520) + .5*n) + .18*bell(t-.05, 116, 27))


if __name__ == "__main__":
    main()
