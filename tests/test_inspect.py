from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
import dvt_entry
from dvt import inspection


class InspectTest(unittest.TestCase):
    def check_row(self, duration, expected):
        phrase = dict(sid="Line_1", text_sid="Text", speaker="pc")
        event = dict(name="Start", files={"English(US)": "voice.wav"}, problems=[])
        with (
            patch.object(inspection.dialog, "load_dialog", return_value=dict(sid="D", phrases=[phrase])),
            patch.object(inspection.paths, "mod_dir", return_value=Path("example")),
            patch.object(Path, "rglob", return_value=[Path("D_Voiceover.uasset")]),
            patch.object(inspection.texttool, "find_topic_assets", return_value=["topic"]),
            patch.object(inspection.texttool, "phrase_texts", return_value={"Text": {"English": "Hello"}}),
            patch.object(inspection, "bindings", return_value={"Line_1": "Start"}),
            patch.object(inspection.paths, "wwise_project", return_value="project"),
            patch.object(inspection.wwise_read, "voice_events", return_value=[event]),
            patch.object(inspection.audio, "duration", side_effect=[duration]),
            patch.object(inspection.log, "info") as info,
        ):
            self.assertEqual(dvt_entry.main(["inspect", "mod", "D"]), 0)
            info.assert_called_with("Line_1 | pc | Hello | Start | " + expected)

    def test_audio(self):
        self.check_row(1.25, "voice.wav | 1.250 s")

    def test_missing_audio(self):
        self.check_row(FileNotFoundError(), "missing WAV: voice.wav")