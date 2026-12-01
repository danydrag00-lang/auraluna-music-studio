"""Seeded flute melodies. Each phrase answers the previous phrase in the same key."""
import numpy as np

# Scale degrees in a major pentatonic scale, beat lengths and tempo for each tune.
TUNES = {
    "morning_flute": (82, (0, 1, 2, 4, 3, 2), (1, .5, .5, 1, 1, 2)),
    "garden_flute": (92, (2, 3, 4, 2, 1, 3, 2), (.75, .25, 1, .5, .5, 1, 2)),
    "moonlit_flute": (62, (4, 3, 2, 0, 1), (2, 1, 1.5, 1.5, 2)),
}


def melody(style, seconds, tonic, rng):
    bpm, degrees, beats = TUNES[style]
    beat = 60 / (bpm + rng.uniform(-3, 3))
    scale = (0, 2, 4, 7, 9)
    time = .18
    phrase = 0
    while time < seconds - .25:
        answer = phrase % 2 == 1
        line = list(reversed(degrees)) if answer else list(degrees)
        if phrase > 1:
            i = int(rng.integers(1, len(line) - 1))
            line[i] = max(0, min(5, line[i] + int(rng.choice([-1, 1]))))
        if answer:
            line[-1] = 0
        for degree, length in zip(line, beats):
            if time >= seconds - .2:
                return
            pitch = tonic + scale[degree % 5] + 12 * (degree // 5)
            end = min(seconds, time + beat * length * rng.uniform(.83, .95))
            yield pitch, time, end, int(rng.integers(48, 66))
            time += length * beat
        time += beat * (.5 if style == "garden_flute" else 1)
        phrase += 1
