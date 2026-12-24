"""WAV facts without numpy: duration from the RIFF header (PCM, IEEE float, WAVE_FORMAT_EXTENSIBLE)."""
import struct
from pathlib import Path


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
                body = handle.read(size)
                tag, channels, rate, _, block, bits = struct.unpack("<HHIIHH", body[:16])
                fmt = {"tag": tag, "channels": channels, "rate": rate, "block": block, "bits": bits}
            elif cid == b"data":
                data_size = size
                break
            else:
                handle.seek(size, 1)
            if size % 2:
                handle.seek(1, 1)
    if fmt is None or data_size is None or not fmt["block"] or not fmt["rate"]:
        raise ValueError("incomplete WAV header: %s" % path)
    frames = data_size // fmt["block"]
    return {"duration": frames / fmt["rate"], "rate": fmt["rate"], "channels": fmt["channels"],
            "bits": fmt["bits"], "frames": frames}


def duration(path):
    return wav_info(Path(path))["duration"]
