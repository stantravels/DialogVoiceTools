"""DialogVoiceTools: voiceover binding and lip sync for Zone Kit dialogs.

Pure standard library: numpy in Zone Kit's Python does not import (probe 2026-12-12).
"""
from pathlib import Path

__version__ = "1.1.0"
INIT_DONE = False  # set by init_unreal.py when Zone Kit runs it at editor start

PYTHON_DIR = Path(__file__).resolve().parent.parent          # <plugin>/Content/Python
PLUGIN_DIR = PYTHON_DIR.parent.parent                        # <plugin>
SAVED_DIR = PLUGIN_DIR / "Saved" / "dvt"                     # reports, caches (not packaged, gitignored)
RHUBARB_EXE = PLUGIN_DIR / "ThirdParty" / "rhubarb" / "rhubarb.exe"
