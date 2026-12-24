"""Refresh DialogVoiceTools actions in an open Zone Kit editor."""
import importlib
import sys

import unreal


for name in (
    "dvt.log",
    "dvt.progress",
    "dvt.wwise_read",
    "dvt.voice_check",
    "dvt.editor_build",
    "dvt.lip_cues",
    "dvt.face_animation",
    "dvt.lip_build",
    "dvt.result_dialog",
    "dvt.donor_dialog",
    "dvt_entry",
    "dvt.editor_menu",
):
    module = sys.modules.get(name)
    if module is None:
        importlib.import_module(name)
    else:
        importlib.reload(module)

from dvt import editor_menu

editor_menu.register()
unreal.log("DVT: Dialog Voice Tools actions and context menu reloaded successfully.")
