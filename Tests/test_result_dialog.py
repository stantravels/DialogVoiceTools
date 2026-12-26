import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Content" / "Python"))
import dvt_entry
from dvt import log, progress, voice_check


class ResultDialogTests(unittest.TestCase):
    def setUp(self):
        self.message = Mock()
        self.task = Mock()
        self.task.should_cancel.return_value = False
        self.scope = Mock()
        self.scope.__enter__ = Mock(return_value=self.task)
        self.scope.__exit__ = Mock(return_value=False)
        unreal = SimpleNamespace(
            EditorDialog=SimpleNamespace(show_message=self.message),
            AppMsgCategory=SimpleNamespace(SUCCESS="success", ERROR="error", INFO="info"),
            AppMsgType=SimpleNamespace(OK="ok"),
            ScopedSlowTask=Mock(return_value=self.scope),
        )
        self.unreal = patch.dict(sys.modules, {"unreal": unreal})
        self.unreal.start()
        self.addCleanup(self.unreal.stop)

    def test_check_result_contains_matched_count_and_language(self):
        row = {"phrase": {"sid": "Test_000"}, "asset": "/Mod/Test_000",
               "sources": {"English(US)": {"seconds": 1.0}}}
        with patch.object(voice_check, "validate", return_value=([row], [])):
            self.assertEqual(dvt_entry.main(["check", "Mod", "Dialog"], source="asset context menu"), 0)
        title, body, _ = self.message.call_args.args
        self.assertIn("Completed", title)
        self.assertIn("Matched phrases: 1", body)
        self.assertIn("English(US)", body)
        self.assertEqual(self.message.call_args.kwargs["message_category"], "success")

    def test_check_failure_contains_errors_and_preserves_cli_code(self):
        reason = "Test_001 | expected exactly one Wwise Event, found 0"
        with patch.object(voice_check, "validate", return_value=([], [reason])):
            self.assertEqual(dvt_entry.main(["check", "Mod", "Dialog"], source="asset context menu"), 1)
            self.assertEqual(dvt_entry.main(["check", "Mod", "Dialog"], source="cli"), 1)
        self.message.assert_called_once()
        title, body, _ = self.message.call_args.args
        self.assertIn("Failed", title)
        self.assertIn(reason, body)
        self.assertEqual(self.message.call_args.kwargs["message_category"], "error")

    def test_build_exception_is_shown_without_traceback(self):
        def fail(args, source):
            log.error("Missing Wwise Event: Test_001")
            raise RuntimeError("Voice check failed; no build assets were written")

        with patch.dict(dvt_entry.COMMANDS, {"build_voiceover": fail}):
            self.assertEqual(dvt_entry.main(["build_voiceover", "Mod", "Dialog"],
                                           source="asset context menu"), 1)
        body = self.message.call_args.args[1]
        self.assertIn("Missing Wwise Event: Test_001", body)
        self.assertIn("Voice check failed", body)
        self.assertNotIn("Traceback", body)

    def test_menu_actions_show_one_success_result(self):
        def passed(args, source):
            log.summary("Verified 20 phrases")
            return 0

        for action in ("check_lip_donors", "build_voiceover", "build_lip_sync"):
            self.message.reset_mock()
            with patch.dict(dvt_entry.COMMANDS, {action: passed}):
                self.assertEqual(dvt_entry.main([action, "Mod", "Dialog"], source="asset context menu"), 0)
            self.message.assert_called_once()
            self.assertIn("Verified 20 phrases", self.message.call_args.args[1])

    def test_cancel_stops_before_save_and_closes_progress_dialog(self):
        save = Mock()

        def build(args, source):
            progress.step("Saving Voiceover")
            save()
            return 0

        self.task.should_cancel.return_value = True
        with patch.dict(dvt_entry.COMMANDS, {"build_voiceover": build}):
            self.assertEqual(dvt_entry.main(["build_voiceover", "Mod", "Dialog"],
                                           source="asset context menu"), progress.CANCELLED)
        save.assert_not_called()
        self.task.make_dialog.assert_called_once_with(True)
        self.scope.__exit__.assert_called_once()
        self.assertIn("Cancelled", self.message.call_args.args[0])
        self.assertEqual(self.message.call_args.kwargs["message_category"], "info")


if __name__ == "__main__":
    unittest.main()
