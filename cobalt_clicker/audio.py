"""Lightweight non-blocking audio cues for CobaltClick (PipeWire / PulseAudio / ALSA)."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path


class AudioCuePlayer:
    """Synthesizes subtle, refined low-volume sine chimes for start/pause/stop/kill events."""

    def __init__(self) -> None:
        self.enabled: bool = False
        self._player = self._detect_player()
        self._cache_dir = Path(tempfile.gettempdir()) / "cobalt-clicker-audio"
        self._sounds: dict[str, Path] = {}
        if self._player:
            self._prepare_tones()

    @staticmethod
    def _detect_player() -> list[str] | None:
        if shutil.which("pw-play"):
            return ["pw-play"]
        if shutil.which("paplay"):
            return ["paplay"]
        if shutil.which("aplay"):
            return ["aplay", "-q"]
        return None

    def _write_tone(self, path: Path, freqs: list[tuple[float, float]], volume: float = 0.22) -> None:
        sample_rate = 22050
        samples = bytearray()
        for freq, dur in freqs:
            n_frames = int(sample_rate * dur)
            fade = max(1, int(sample_rate * 0.012))
            for i in range(n_frames):
                env = 1.0
                if i < fade:
                    env = i / fade
                elif i > n_frames - fade:
                    env = (n_frames - i) / fade
                val = math.sin(2.0 * math.pi * freq * (i / sample_rate)) * volume * env
                samples.extend(struct.pack("<h", int(max(-1.0, min(1.0, val)) * 32767)))
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(samples))

    def _prepare_tones(self) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            specs = {
                "start": [(520.0, 0.06), (740.0, 0.08)],
                "stop": [(620.0, 0.06), (420.0, 0.08)],
                "pause": [(480.0, 0.07)],
                "kill": [(360.0, 0.07), (260.0, 0.11)],
                "tick": [(660.0, 0.035)],
            }
            for name, freqs in specs.items():
                p = self._cache_dir / f"{name}.wav"
                if not p.exists():
                    self._write_tone(p, freqs)
                self._sounds[name] = p
        except OSError:
            pass

    def play(self, cue: str) -> None:
        if not self.enabled or not self._player:
            return
        path = self._sounds.get(cue)
        if not path or not path.exists():
            return
        try:
            subprocess.Popen(
                self._player + [str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
