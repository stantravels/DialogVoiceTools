"""Prepare animation frame weights from Rhubarb cues or nonverbal audio."""
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import RHUBARB_EXE, audio

FPS = 60
SHAPES = "ABCDEFGX"
SPEECH_SIGMA = 0.045
NONVERBAL_SIGMA = 0.120
EMOTION_TAGS = {"laughs": "laugh", "сміється": "laugh"}
BRACKET_CUE = re.compile(r"\[([^\[\]]+)\]")


def executable():
    path = Path(os.environ.get("DVT_RHUBARB", str(RHUBARB_EXE)))
    if not path.is_file():
        raise RuntimeError("Rhubarb Lip Sync is missing: " + str(path))
    return path


def _speech(exe, path, language, transcript, times, duration):
    with tempfile.TemporaryDirectory(prefix="dvt-rhubarb-") as temp:
        command = [str(exe), "-f", "json", "--extendedShapes", "GX", "--threads", "1",
                   "-r", "pocketSphinx" if language == "English(US)" and transcript else "phonetic"]
        if language == "English(US)" and transcript:
            text = Path(temp) / "transcript.txt"
            text.write_text(transcript, encoding="utf-8")
            command.extend(["-d", str(text)])
        command.append(audio.rhubarb_input(path, temp))
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError("Rhubarb failed for %s: %s" % (path, result.stderr[-1500:]))
    cues = json.loads(result.stdout)["mouthCues"]
    if not cues or any(cue["value"] not in SHAPES for cue in cues):
        raise RuntimeError("No valid Rhubarb cues: " + path)
    return _speech_weights(cues, times, duration), len(cues)


def _ease(value):
    value = max(0.0, min(1.0, value))
    return value ** 3 * (value * (value * 6 - 15) + 10)


def _speech_weights(cues, times, duration):
    """Blend cue intervals while holding closed and neutral poses at their centers."""
    root_two_sigma = math.sqrt(2) * SPEECH_SIGMA

    def cdf(offset):
        return 0.5 * (1.0 + math.erf(offset / root_two_sigma))

    result = []
    for at in times:
        if at <= 0 or at >= duration:
            result.append({"X": 1.0})
            continue
        weights = {"X": cdf(cues[0]["start"] - at) + 1.0 - cdf(cues[-1]["end"] - at)}
        guards = []
        for cue in cues:
            start, end, shape = cue["start"], cue["end"], cue["value"]
            portion = cdf(end - at) - cdf(start - at)
            if portion > 0:
                weights[shape] = weights.get(shape, 0.0) + portion
            if shape not in ("A", "X"):
                continue
            half = (end - start) / 2
            center = start + half
            hold = min(0.009, half * 0.2)
            if shape == "X":
                hold = max(hold, half - 0.05)
            outer = half + 0.035
            strength = _ease(1.0 - max(0.0, abs(at - center) - hold) / (outer - hold))
            if strength > 0:
                guards.append((min(1.0, strength), shape))
        total = sum(weights.values())
        weights = {shape: value / total for shape, value in weights.items()}
        full = next((shape for strength, shape in guards if strength >= 1.0), None)
        if full:
            weights = {full: 1.0}
        elif guards:
            gain = 1.0 - math.prod(1.0 - strength for strength, _ in guards)
            scores = [(strength / (1.0 - strength), shape) for strength, shape in guards]
            scale = gain / sum(score for score, _ in scores)
            weights = {shape: value * (1.0 - gain) for shape, value in weights.items()}
            for score, shape in scores:
                weights[shape] = weights.get(shape, 0.0) + score * scale
        fade = _ease(min(at / 0.08, (duration - at) / 0.08))
        weights = {shape: value * fade for shape, value in weights.items() if value > 0}
        weights["X"] = weights.get("X", 0.0) + 1.0 - fade
        result.append(weights)
    return result


def speech_text(transcript):
    text = re.sub(r"\s+", " ", BRACKET_CUE.sub(" ", transcript)).strip()
    return text if any(ch.isalnum() for ch in text) else ""


def emotion_tag(transcript):
    """Use the first recognized cue only when no spoken text remains."""
    if speech_text(transcript):
        return None
    for match in BRACKET_CUE.finditer(transcript):
        emotion = EMOTION_TAGS.get(match.group(1).strip().casefold())
        if emotion:
            return emotion
    return None


def is_laugh(transcript):
    return emotion_tag(transcript) == "laugh"


def _nonverbal(path, times, duration, *, laugh=False):
    info = audio.wav_info(path)
    channels, rate = info["channels"], info["rate"]
    samples = audio.pcm16(path, info)
    levels = []
    for at in times:
        start = max(0, int((at - 0.02) * rate)) * channels
        end = min(len(samples), int((at + 0.02) * rate) * channels)
        window = samples[start:end]
        levels.append(math.sqrt(sum(value * value for value in window) / max(1, len(window))))
    # Smooth the activity envelope across consecutive bursts.
    radius = math.ceil(3 * NONVERBAL_SIGMA * FPS)
    kernel = [math.exp(-0.5 * (step / (NONVERBAL_SIGMA * FPS)) ** 2) for step in range(-radius, radius+1)]
    kernel_sum = sum(kernel)
    smooth = [
        sum(levels[i] * kernel[i - frame + radius]
            for i in range(max(0, frame-radius), min(len(levels), frame+radius+1))) / kernel_sum
        for frame in range(len(levels))
    ]
    scale = sorted(smooth)[int(len(smooth) * 0.90)]
    if scale <= 0:
        raise RuntimeError("No audible nonverbal signal: " + path)
    if laugh:
        # Sustain the open position between adjacent laugh bursts and blend
        # between medium and wide mouth poses, without speech-like closures.
        hold = round(0.12 * FPS)
        result = []
        for frame, (at, level) in enumerate(zip(times, smooth)):
            amount = min(1.0, level / scale)
            held = max(smooth[max(0, frame - hold):frame + hold + 1]) / scale
            activity = _ease((held - 0.04) / 0.20)
            fade = _ease(min(at / 0.24, (duration - at) / 0.28))
            openness = activity * fade * (0.90 + 0.07 * amount)
            wide = 0.24 + 0.20 * amount
            result.append({"X": 1.0 - openness, "C": openness * (1.0 - wide), "D": openness * wide})
        return result
    result = []
    for at, level in zip(times, smooth):
        amount = min(1.0, level / scale)
        activity = _ease((amount - 0.06) / 0.22)
        fade = _ease(min(at / 0.16, (duration - at) / 0.20))
        # Blend toward the mid-open C pose while the sound stays active.
        openness = activity * fade * (0.24 + 0.36 * amount)
        result.append({"X": 1.0 - openness, "C": openness})
    return result


def prepare(exe, source, language, transcript):
    duration = source["seconds"]
    times = [frame / FPS for frame in range(math.ceil(duration * FPS) + 1)]
    path = source["path"]
    if is_laugh(transcript):
        return times, _nonverbal(path, times, duration, laugh=True), "smoothed open-mouth laugh"
    speech = speech_text(transcript)
    if not speech and transcript.lstrip().startswith("["):
        return times, _nonverbal(path, times, duration), "smoothed nonverbal envelope"
    weights, count = _speech(exe, path, language, speech, times, duration)
    if not any(value > 0.05 for frame in weights for shape, value in frame.items() if shape != "X"):
        raise RuntimeError("Rhubarb detected no speech: " + path)
    return times, weights, "%d Rhubarb cues, smoothed" % count
