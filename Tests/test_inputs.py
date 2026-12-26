import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
from dvt import audio, cfg, inspection, lip_cues, texttool, voice_check


class InputTests(unittest.TestCase):
    def test_empty_voiceover(self):
        names = ["DialogRuntimeData", "NameToAsset_AssetContainer", "Voiceover", "None"]
        for tagged in (True, False):
            entries = names + (["Assets", "MapProperty", "NameProperty", "SoftObjectPath"] if tagged else [])
            data = struct.pack("<4I", len(entries), 16, 0, 0)
            for name in entries:
                data += struct.pack("<I", len(name) + 1) + name.encode() + bytes(5)
            data += bytes(8) + struct.pack("<I", 6) + b"Table\0"
            if tagged:
                data += struct.pack("<7I", 4, 0, 5, 0, 2, 6, 0) + bytes(40)
                data += struct.pack("<IBII", 8, 8, 0, 0)
            with tempfile.TemporaryDirectory() as tmp:
                file = Path(tmp) / "Voiceover.uasset"
                file.write_bytes(data)
                self.assertEqual(inspection.bindings(file), {})

    def test_invisible_characters_and_laughter(self):
        text = "Good\u00ad м\u200bо\ufeffд\u2060!"
        data = struct.pack("<i", -len(text)-1) + (text + "\0").encode("utf-16-le")
        self.assertEqual(texttool.read_fstrings(data), [(0, "Good мод!")])
        for text in ("[laughs]...", "[laughs]!", "[сміється]…"):
            self.assertTrue(lip_cues.is_laugh(text))
            self.assertEqual(lip_cues.speech_text(text), "")
        self.assertFalse(lip_cues.is_laugh("[laughs]! Good one"))

    def test_emotion_tags_ignore_symbols_but_not_speech(self):
        for text in ('«[laughs],»', "— [сміється] —", "🎵 *[LAUGHS]* #@+_~", "[sighs] [laughs]"):
            self.assertTrue(lip_cues.is_laugh(text))
        for text in ("Hey, [laughs]", "[laughs] — так", "1 [laughs]", "[laughs] 42", "[sighs]", "laughs"):
            self.assertFalse(lip_cues.is_laugh(text))
        with patch.dict(lip_cues.EMOTION_TAGS, {"angry": "anger"}):
            self.assertEqual(lip_cues.emotion_tag("«[angry]»"), "anger")
            self.assertIsNone(lip_cues.emotion_tag("«[angry]» Stop!"))

    def test_32bit_and_float_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "voice.wav"
            for tag, sample in ((1, struct.pack("<i", 1 << 30)), (3, struct.pack("<f", .5))):
                for extended in (False, True):
                    fmt = struct.pack("<HHIIHH", 65534 if extended else tag, 1, 8000, 32000, 4, 32)
                    if extended:
                        fmt += struct.pack("<HHI", 22, 32, 4) + (audio.PCM_GUID if tag == 1 else audio.FLOAT_GUID)
                    data = sample * 8000
                    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
                    body += b"data" + struct.pack("<I", len(data)) + data
                    file.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
                    event = {"files": {"English(US)": str(file)}, "duplicate_languages": []}
                    sources, errors = voice_check._read_sources(event, ["English(US)"], None)
                    self.assertFalse(errors)
                    self.assertEqual(sources["English(US)"]["seconds"], 1)
                    self.assertEqual(audio.pcm16(file, audio.wav_info(file))[0], 16384)
                    self.assertEqual(audio.wav_info(audio.rhubarb_input(file, tmp))["bits"], 16)

    def test_nonbreaking_spaces(self):
        text = "Good\xa0one,\u202fstalker"
        data = struct.pack("<i", -len(text)-1) + (text + "\0").encode("utf-16-le")
        self.assertEqual(texttool.read_fstrings(data), [(0, "Good one, stalker")])

    def test_refkey_preserves_nesting(self):
        source = """Outer : struct.begin
        Child : struct.begin {refkey=[0]}
        Name = one
        struct.end
        Next = two
        struct.end"""
        self.assertEqual(cfg.parse_text(source), {"Outer": {"Child": {"Name": "one"}, "Next": "two"}})

    def test_mixed_speech(self):
        source = {"path": "voice.wav", "seconds": 1}
        with patch.object(lip_cues, "_speech", return_value=([{"A": 1}], 1)) as speech:
            for text in ("[laughs] Good one, stalker", "Good [sighs] one, stalker"):
                lip_cues.prepare(None, source, "English(US)", text)
                self.assertEqual(speech.call_args.args[3], "Good one, stalker")

    def test_pcm_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bits in (16, 24):
                for extended in (False, True):
                    with self.subTest(bits=bits, extended=extended):
                        width = bits // 8
                        fmt = struct.pack("<HHIIHH", 65534 if extended else 1, 1, 8000, 8000*width, width, bits)
                        if extended:
                            fmt += struct.pack("<HHI", 22, bits, 4) + audio.PCM_GUID
                        data = (b"\x00" * (width-2) + b"\x00\x40") * 8000
                        body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
                        body += b"data" + struct.pack("<I", len(data)) + data
                        file = Path(tmp) / "test.wav"
                        file.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
                        info = audio.wav_info(file)
                        self.assertEqual(audio.pcm16(file, info)[0], 16384)
                        for label in ("[laughs]", "[sighs]"):
                            _, weights, _ = lip_cues.prepare(None, {"path": str(file), "seconds": 1}, "English(US)", label)
                            self.assertGreater(weights[30]["C"], 0)
                        converted = audio.wav_info(audio.rhubarb_input(file, tmp))
                        self.assertEqual((converted["bits"], converted["tag"]), (16, 1))
                        file.write_bytes(file.read_bytes()[:-1])
                        with self.assertRaises(ValueError):
                            audio.wav_info(file)

    def test_fixed_bank_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project.wproj"
            path = project.parent / "GeneratedSoundBanks/Windows/Event/English(US)/Line.json"
            path.parent.mkdir(parents=True)
            event = dict(Name="Line", DurationType="OneShot", DurationMin="1.5", DurationMax="1.5")
            data = {"SoundBanksInfo": {"SoundBanks": [{"Language": "English(US)", "Events": [event]}]}}
            path.write_text(json.dumps(data))
            self.assertEqual(voice_check._bank_duration(project, "Line", "English(US)"), 1.5)
            event["DurationMax"] = "2"
            path.write_text(json.dumps(data))
            self.assertIsNone(voice_check._bank_duration(project, "Line", "English(US)"))
