import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))


class SpeakerDonorsTest(unittest.TestCase):
    def test_cancel_second_form_discards_first_edit(self):
        editor = Mock()
        editor.uclass.return_value = lambda cls: cls
        with patch.dict(sys.modules, {"unreal": editor}), tempfile.TemporaryDirectory() as tmp:
            from dvt import donor_dialog

            path = Path(tmp) / "lip-donors.json"
            original = '{"speakers":{"a":{"head_mesh":"/HeadA"}}}'
            path.write_text(original)
            info = {"sid": "dialog", "phrases": [{"speaker": "a"}, {"speaker": "b"}]}
            with (
                patch.object(donor_dialog.dialog, "load_dialog", return_value=info),
                patch.object(donor_dialog.face_animation, "settings_path", return_value=path),
                patch.object(donor_dialog, "unreal", editor),
            ):
                editor.EditorDialog.show_object_details_view.side_effect = [True, False]
                editor.new_object.return_value.get_editor_property.side_effect = ["", []]
                self.assertEqual(donor_dialog.configure("mod", "dialog"), 0)
                self.assertEqual(editor.EditorDialog.show_object_details_view.call_count, 2)
                self.assertEqual(path.read_text(), original)

    def test_interleaved_speakers_and_legacy_settings(self):
        editor = Mock()
        editor.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
        with patch.dict(sys.modules, {"unreal": editor}), tempfile.TemporaryDirectory() as tmp:
            from dvt import face_animation, lip_build

            path = Path(tmp) / "lip-donors.json"
            with patch.object(face_animation, "settings_path", return_value=path):
                path.write_text(json.dumps({"head_mesh": "/HeadA", "clips": ["/ClipA"]}))
                self.assertEqual(face_animation.read_settings("mod", "dialog", ["a"]),
                                 {"a": ("/HeadA", ["/ClipA"])})
                path.write_text(json.dumps({"speakers": {
                    "a": {"head_mesh": "/HeadA"}, "b": {"head_mesh": "/HeadB"},
                }}))
                phrases = [dict(sid=str(i), text_sid=str(i), speaker=name)
                           for i, name in enumerate(("a", "pc", "b", "a"))]
                source = {"path": path, "seconds": 1}
                languages = ["English(US)", "Ukrainian(UA)"]
                rows = [dict(phrase=p, sources=dict.fromkeys(languages, source)) for p in phrases]
                texts = {p["text_sid"]: {"English": "Hello", "Ukrainian": "Привіт"} for p in phrases}
                with (
                    patch.object(lip_build, "unreal", editor),
                    patch.object(lip_build.dialog, "load_dialog", return_value={"phrases": phrases}),
                    patch.object(lip_build.texttool, "find_topic_assets", return_value=[path]),
                    patch.object(lip_build.texttool, "phrase_texts", return_value=texts),
                    patch.object(face_animation, "palette", side_effect=lambda n, m, d, cfg, **kw: (cfg[0],)),
                    patch.object(face_animation, "existing_clip", return_value=(None, True)),
                ):
                    table = Mock()
                    table.package = "/mod/dialog_FaceAnimation"
                    table.file = Path(tmp) / "FaceAnimation.uasset"
                    table.values.return_value = {}
                    saved = {}
                    table.save.side_effect = saved.update
                    with (
                        patch.object(lip_build.editor_build, "prepare", return_value=(Mock(), Path(tmp), rows)),
                        patch.object(lip_build.editor_build, "RuntimeTable", return_value=table),
                        patch.object(lip_build.lip_cues, "executable", return_value="rhubarb"),
                        patch.object(lip_build, "_prepare_cues", return_value=[([], [], "test")] * 6),
                        patch.object(lip_build, "_entries", side_effect=lambda old, slots: slots),
                        patch.object(lip_build.inspection, "face_bindings", side_effect=lambda _: {
                            sid: {lip_build.wwise_read.WWISE_TO_TABLE_LANGUAGE[lang]: target
                                  for lang, target in row.items()} for sid, row in saved.items()
                        }),
                        patch.object(face_animation, "build") as build,
                    ):
                        build.side_effect = lambda package, *args, **kw: Mock(
                            get_path_name=Mock(return_value=package + "." + package.split("/")[-1]))
                        self.assertEqual(lip_build.build("mod", "dialog", languages), 0)
                    self.assertEqual([call.args[2][0] for call in build.call_args_list],
                                     ["/HeadA", "/HeadA", "/HeadB", "/HeadB", "/HeadA", "/HeadA"])
                    table.save.assert_called_once()
                    self.assertEqual(set(saved), {"0", "2", "3"})
                    self.assertTrue(all(set(row) == set(languages) for row in saved.values()))
