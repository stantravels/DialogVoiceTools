"""Read PCM WAV files, including extensible headers on older Zone Kit Python builds."""
import array
import math
import struct
import wave
from pathlib import Path


PCM_GUID = bytes.fromhex("0100000000001000800000aa00389b71")
FLOAT_GUID = bytes.fromhex("0300000000001000800000aa00389b71")


def wav_info(path):
    """{"duration", "rate", "channels", "bits", "frames"}; raises ValueError for non-WAV data."""
    with open(path, "rb") as handle:
        head = handle.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError("not a RIFF/WAVE file: %s" % path)
        fmt = None
        data_size = None
        while True:
            chunk = handle.read(8)
            if len(chunk) < 8:
                break
            cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if cid == b"fmt ":
                body = handle.read(min(size, 40))
                if len(body) < 16:
                    raise ValueError("Incomplete WAV format chunk")
                handle.seek(size - len(body), 1)
                tag, channels, rate, _, block, bits = struct.unpack("<HHIIHH", body[:16])
                if tag == 0xfffe:
                    if len(body) < 40 or struct.unpack_from("<H", body, 16)[0] < 22:
                        raise ValueError("Incomplete extensible WAV header")
                    encoding = {PCM_GUID: 1, FLOAT_GUID: 3}.get(body[24:40])
                else:
                    encoding = tag
                widths = {1: (8, 16, 24, 32), 3: (32, 64)}
                if bits not in widths.get(encoding, ()) or not channels or block != channels * (bits // 8):
                    raise ValueError("Expected PCM or IEEE float WAV with valid sample width")
                fmt = {"tag": tag, "encoding": encoding, "channels": channels, "rate": rate,
                       "block": block, "bits": bits}
            elif cid == b"data":
                data_size = size
                break
            else:
                handle.seek(size, 1)
            if size % 2:
                handle.seek(1, 1)
        if fmt is None or data_size is None or not fmt["block"] or not fmt["rate"]:
            raise ValueError("incomplete WAV header: %s" % path)
        offset = handle.tell()
        if data_size % fmt["block"] or offset + data_size > handle.seek(0, 2):
            raise ValueError("Truncated or incomplete WAV frames")
    frames = data_size // fmt["block"]
    return {"duration": frames / fmt["rate"], "rate": fmt["rate"], "channels": fmt["channels"],
            "bits": fmt["bits"], "frames": frames, "offset": offset, "tag": fmt["tag"],
            "encoding": fmt["encoding"]}


def pcm16(path, info):
    if info["channels"] not in (1, 2):
        raise ValueError("Lip sync requires mono or stereo WAV")
    with open(path, "rb") as handle:
        handle.seek(info["offset"])
        size = info["frames"] * info["channels"] * (info["bits"] // 8)
        data = handle.read(size)
    if len(data) != size:
        raise ValueError("WAV changed during processing")
    if info["encoding"] == 3:
        samples = array.array("f" if info["bits"] == 32 else "d", data)
        if not all(map(math.isfinite, samples)):
            raise ValueError("Non-finite WAV sample")
        return array.array("h", (round(max(-1.0, min(value, 32767 / 32768)) * 32768) for value in samples))
    if info["bits"] == 8:
        return array.array("h", ((value - 128) << 8 for value in data))
    if info["bits"] > 16:
        width = info["bits"] // 8
        converted = bytearray(len(data) // width * 2)
        converted[0::2] = data[width-2::width]
        converted[1::2] = data[width-1::width]
        data = converted
    return array.array("h", data)


def rhubarb_input(path, folder):
    info = wav_info(path)
    if info["bits"] == 16 and info["tag"] == 1 and info["channels"] in (1, 2):
        return str(path)
    target = str(Path(folder) / "speech.wav")
    with wave.open(target, "wb") as wav:
        wav.setparams((info["channels"], 2, info["rate"], 0, "NONE", ""))
        wav.writeframes(pcm16(path, info).tobytes())
    return target


def duration(path):
    return wav_info(Path(path))["duration"]
