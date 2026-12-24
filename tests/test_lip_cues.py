import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
from dvt import lip_cues


class LipCueTests(unittest.TestCase):
    def test_speech_blends_open_shapes_and_retains_closure(self):
        cues = [
            {"start": 0.0, "end": 0.2, "value": "X"},
            {"start": 0.2, "end": 0.4, "value": "B"},
            {"start": 0.4, "end": 0.6, "value": "D"},
            {"start": 0.6, "end": 0.68, "value": "A"},
            {"start": 0.68, "end": 1.0, "value": "X"},
        ]
        weights = lip_cues._speech_weights(cues, (0.0, 0.4, 0.64, 0.8, 1.0), 1.0)
        self.assertAlmostEqual(weights[1]["B"], 0.5, places=2)
        self.assertAlmostEqual(weights[1]["D"], 0.5, places=2)
        self.assertEqual(weights[2]["A"], 1.0)
        for i in (0, 3, 4):
            self.assertEqual(weights[i]["X"], 1.0)
        for frame in weights:
            self.assertAlmostEqual(sum(frame.values()), 1.0)

    def test_laugh_sustains_a_mixed_open_pose(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "laugh.wav")
            rate = 8000
            with wave.open(path, "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                samples = [
                    int(12000 * math.sin(i * 0.2)) if 0.1 < i / rate < 0.9 and (i % 1600) < 800 else 0
                    for i in range(rate)
                ]
                wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))
            source = {"path": path, "seconds": 1.0}
            _, weights, _ = lip_cues.prepare(None, source, "English(US)", "[laughs]")
            _, ukrainian, _ = lip_cues.prepare(None, source, "Ukrainian(UA)", "[сміється]")
            _, other, _ = lip_cues.prepare(None, source, "English(US)", "[sighs]")
        self.assertEqual(weights, ukrainian)
        opening = [frame["C"] + frame["D"] for frame in weights]
        self.assertEqual((opening[0], opening[-1]), (0.0, 0.0))
        self.assertGreater(min(opening[18:42]), 0.85)
        self.assertLessEqual(max(opening), 0.97)
        self.assertAlmostEqual(max(frame["C"] for frame in other), 0.6)
        self.assertTrue(all(set(frame) == {"X", "C", "D"} for frame in weights))
        self.assertTrue(all(set(frame) == {"X", "C"} for frame in other))
        for frame in weights:
            self.assertAlmostEqual(sum(frame.values()), 1.0)


if __name__ == "__main__":
    unittest.main()
