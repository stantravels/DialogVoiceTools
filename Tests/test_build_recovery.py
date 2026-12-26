import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
from dvt import progress


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        editor = Mock()
        with patch.dict(sys.modules, {"unreal": editor}):
            from dvt import editor_build, face_animation, lip_build
        self.editor = editor
        self.face = face_animation
        self.build = editor_build
        self.lip = lip_build
        for module in (editor_build, face_animation, lip_build):
            change = patch.object(module, "unreal", editor)
            change.start()
            self.addCleanup(change.stop)

    def test_partial_cues_skip_only_bad_locale(self):
        jobs = [SimpleNamespace(phrase="Line", language=lang, transcript="Hi", source={})
                for lang in ("English(US)", "Ukrainian(UA)")]
        def prepare(exe, source, language, text):
            if language == "Ukrainian(UA)":
                raise RuntimeError("No speech")
            return ([], [], "ok")
        with patch.object(self.lip.lip_cues, "prepare", side_effect=prepare):
            with self.assertRaisesRegex(RuntimeError, "No speech"):
                self.lip._prepare_cues(None, jobs)
            self.assertEqual(self.lip._prepare_cues(None, jobs, True), [([], [], "ok"), None])

    def test_failed_clip_write(self):
        assets = self.editor.EditorAssetLibrary
        self.editor.AnimSequence = Mock
        assets.does_asset_exist.return_value = False
        assets.find_package_referencers_for_asset.return_value = []
        clip = Mock()
        clip.get_path_name.return_value = "/mod/clip.clip"
        assets.duplicate_loaded_asset.return_value = clip
        reload = self.editor.EditorLoadingAndSavingUtils.reload_packages
        reload.return_value = (True, "")
        with patch.object(self.face, "write_keys", side_effect=RuntimeError("Bad keys")):
            for existing in (None, clip):
                with self.assertRaisesRegex(RuntimeError, "Bad keys"):
                    self.face.build("/mod/clip", "signature", [Mock()], 1, [], [], existing)
        assets.delete_loaded_asset.assert_called_once_with(clip)
        reload.assert_called_once()

    def test_recovery_checks_saved_file_signature_and_dirty_state(self):
        editor = self.editor
        editor.AnimSequence = Mock
        clip = Mock(get_path_name=Mock(return_value="/mod/clip.clip"))
        editor.load_asset.return_value = clip
        utils = editor.EditorLoadingAndSavingUtils
        utils.reload_packages.return_value = (False, "")
        marker = editor.EditorAssetLibrary.get_metadata_tag
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(self.face.paths, "mod_dir", return_value=Path(tmp)),
            patch.object(self.face, "write_keys", side_effect=RuntimeError("Bad keys")),
        ):
            backup = Path(tmp) / "backup"
            backup.mkdir()
            (backup / "clip.uasset").write_bytes(b"saved")
            file = Path(tmp) / "Content/clip.uasset"
            file.parent.mkdir()
            for case in ("verified", "file", "signature", "dirty", "missing"):
                with self.subTest(case=case):
                    file.write_bytes(b"changed" if case == "file" else b"saved")
                    marker.side_effect = ["old", "new" if case == "signature" else "old"]
                    utils.get_dirty_content_packages.return_value = [
                        Mock(get_path_name=Mock(return_value="/mod/clip"))
                    ] if case == "dirty" else []
                    editor.load_asset.return_value = None if case == "missing" else clip
                    with self.assertRaises(RuntimeError) as failure:
                        self.face.build("/mod/clip", "new", [Mock()], 1, [], [], clip, backup=backup,
                                        label="Laugh05 (English(US))")
                    message = str(failure.exception)
                    self.assertIn("Failed to write animation keys for Laugh05 (English(US))", message)
                    self.assertIn(str(backup), message)
                    if case == "verified":
                        self.assertIn("Zone Kit did not confirm the reload", message)
                        self.assertIn("You can retry Build Lip Sync", message)
                    else:
                        self.assertIn("Recovery could not be verified", message)
                        self.assertNotIn("You can retry", message)

    def test_replace_requires_approval_and_preserves_other_language(self):
        saved = {"Line": {"English": "/old", "Ukrainian": "/keep"}}
        table = Mock()
        table.file.is_file.return_value = True
        slots = {"Line": {"English(US)": "/new"}}
        with (
            patch.object(self.lip.inspection, "face_bindings", return_value=saved),
            patch.object(self.lip, "_entries", side_effect=lambda old, rows: rows),
        ):
            dialog = self.editor.EditorDialog.show_message
            dialog.return_value = self.editor.AppReturnType.NO
            with self.assertRaises(progress.Cancelled):
                self.lip._table_update(table, slots)
            dialog.return_value = self.editor.AppReturnType.YES
            _, expected = self.lip._table_update(table, slots)
            self.assertEqual(expected["Line"], {"English": "/new", "Ukrainian": "/keep"})

    def test_backup_copies_table_and_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "Table.uasset"
            file.write_bytes(b"table")
            file.with_suffix(".uexp").write_bytes(b"data")
            with patch.object(self.build.paths, "output_dir", return_value=Path(tmp)):
                backup = self.build.backup_files("mod", "dialog", [file])
            self.assertEqual((backup / file.name).read_bytes(), b"table")
            self.assertEqual((backup / "Table.uexp").read_bytes(), b"data")

    def test_cleanup_uses_disk_locales_and_can_empty_voiceover(self):
        editor = self.editor
        editor.get_editor_subsystem.return_value.get_game_world.return_value = None
        editor.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
        voice, face = Mock(), Mock()
        voice.values.return_value = {"Deleted": "Event"}
        face.values.return_value = {"Keep": {"English": "/en"}, "Deleted": {}}
        keep = {"Keep": {"English": "/en", "Ukrainian": "/ua"}}
        blueprint = Mock(get_path_name=Mock(return_value="/mod/Dialog.Dialog"))
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(self.build, "resolve_dialog", return_value=(blueprint, Path(tmp))),
            patch.object(self.build, "RuntimeTable", side_effect=[voice, face]),
            patch.object(self.build.dialog, "load_dialog", return_value={"phrases": [{"sid": "Keep"}]}),
            patch.object(self.build, "confirm_changes"),
            patch.object(self.build.inspection, "bindings", side_effect=[{"Deleted": "Event"}, {}]),
            patch.object(self.build.inspection, "face_bindings", side_effect=[dict(keep, Deleted={}), keep]),
            patch.object(self.lip, "_entries", side_effect=lambda old, rows: rows),
        ):
            self.build.cleanup("mod", "Dialog", "/mod/Dialog")
        voice.save.assert_called_once_with({})
        face.save.assert_called_once_with({"Keep": {"English(US)": "/en", "Ukrainian(UA)": "/ua"}})

    def test_cleanup_only_offers_unreferenced_generated_clips(self):
        editor = self.editor
        editor.AnimSequence = Mock
        editor.get_editor_subsystem.return_value.get_game_world.return_value = None
        editor.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
        assets = editor.EditorAssetLibrary
        assets.find_package_referencers_for_asset.side_effect = lambda name, check: (
            ["/Other"] if name.endswith("Shared") else [])
        assets.get_metadata_tag.side_effect = lambda clip, key: (
            "" if clip.get_path_name().endswith("Manual") else "a"*64)
        editor.load_asset.side_effect = lambda package: Mock(get_path_name=Mock(return_value=package))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Animations/Face/DVT/Dialog"
            folder.mkdir(parents=True)
            for name in ("Keep", "Shared", "Manual", "Removed"):
                (folder / f"AS_FAC_EN_{name}.uasset").write_bytes(b"clip")
            table = Mock()
            table.file.is_file.return_value = False
            blueprint = Mock(get_path_name=Mock(return_value="/mod/Dialog.Dialog"))
            with (
                patch.object(self.build, "resolve_dialog", return_value=(blueprint, Path(tmp))),
                patch.object(self.build, "RuntimeTable", return_value=table),
                patch.object(self.build.dialog, "load_dialog", return_value={"phrases": [{"sid": "Keep"}]}),
                patch.object(self.build, "confirm_changes", side_effect=progress.Cancelled) as confirm,
            ):
                with self.assertRaises(progress.Cancelled):
                    self.build.cleanup("mod", "Dialog", "/mod/Dialog")
            self.assertEqual(confirm.call_args.args[1], ["/mod/Animations/Face/DVT/Dialog/AS_FAC_EN_Removed"])
            assets.delete_loaded_asset.assert_not_called()
