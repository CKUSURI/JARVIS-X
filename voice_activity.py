"""Bounded speech gate for 100 ms PCM windows."""
from array import array
from collections import deque
import math


def rms(pcm):
    samples = array("h", pcm)
    return math.sqrt(sum(x * x for x in samples) / len(samples)) if samples else 0


class SpeechGate:
    def __init__(self):
        self.noise = 45.0
        self.pre_roll = deque(maxlen=7)
        self.frames = []
        self.frames_seen = 0
        self.voiced = 0
        self.quiet = 0

    def feed(self, pcm):
        self.frames_seen += 1
        level = rms(pcm)
        active = level >= max(155, self.noise * 3)
        if not self.frames:
            self.pre_roll.append(pcm)
            self.voiced = self.voiced + 1 if active else 0
            if not active:
                self.noise = 0.95 * self.noise + 0.05 * level
            if self.voiced >= 2:
                self.frames.extend(self.pre_roll)
            return False
        self.frames.append(pcm)
        self.quiet = 0 if active else self.quiet + 1
        return self.quiet >= 10
