"""Distinct sounds per stage, generated once as WAV files. Replace a file to use your own."""
from __future__ import annotations

import logging
import math
import struct
import sys
import wave
from pathlib import Path

from ..config import data_dir

log = logging.getLogger("nqa.sound")
RATE = 44100
# (frequency Hz, seconds) sequences
TUNES = {
    "developing": [(523, .14), (0, .04), (523, .14)],
    "armed": [(587, .13), (0, .03), (784, .13), (0, .03), (988, .22)],
    "entry": [(1319, .10), (0, .03), (1319, .10), (0, .03), (1760, .30), (0, .10)] * 2,
    "invalidated": [(392, .18), (0, .03), (262, .30)],
    "warning": [(740, .20), (0, .08), (740, .20)],
    "error": [(330, .25), (0, .06), (330, .25), (0, .06), (330, .40)],
}
ALIAS = {"rr_wait": "developing", "news": "warning", "info": "warning"}


def ensure() -> Path:
    folder = data_dir() / "sounds"
    folder.mkdir(exist_ok=True)
    for name, tune in TUNES.items():
        f = folder / f"{name}.wav"
        if f.exists():
            continue
        pcm = bytearray()
        for hz, sec in tune:
            total = int(RATE * sec)
            for i in range(total):
                env = min(1, i / 300, (total - i) / 900)
                x = math.sin(2 * math.pi * hz * i / RATE) + .3 * math.sin(4 * math.pi * hz * i / RATE)
                pcm += struct.pack("<h", int(15000 * env * x) if hz else 0)
        with wave.open(str(f), "wb") as w:
            w.setparams((1, 2, RATE, 0, "NONE", ""))
            w.writeframes(bytes(pcm))
    return folder


def play(stage: str) -> None:
    if sys.platform != "win32":
        raise RuntimeError("sound needs Windows")
    import winsound
    f = ensure() / f"{ALIAS.get(stage, stage)}.wav"
    winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
