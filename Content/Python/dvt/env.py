"""Environment report: where the plugin runs from and whether Kit put Content/Python on sys.path."""
import json
import os
import platform
import sys
import time
from pathlib import Path

from . import PLUGIN_DIR, PYTHON_DIR, RHUBARB_EXE, SAVED_DIR, __version__
from . import log


def _norm(path):
    try:
        return str(Path(path).resolve()).lower()
    except (OSError, ValueError):
        return str(path).lower()


def report(source="cli"):
    in_kit = "unreal" in sys.modules
    result = {
        "version": __version__,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "in_kit": in_kit,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "plugin_dir": str(PLUGIN_DIR),
        "loaded_from": os.path.abspath(sys.modules["dvt"].__file__),
        "sys_path_plugin_entries": [p for p in sys.path if "dialogvoicetools" in str(p).lower()],
        "python_dir_on_sys_path": any(_norm(p) == _norm(PYTHON_DIR) for p in sys.path if p),
        "init_unreal_ran": bool(getattr(sys.modules.get("dvt"), "INIT_DONE", False)),
        "rhubarb_present": RHUBARB_EXE.is_file(),
    }
    if in_kit:
        import unreal
        result["engine"] = unreal.SystemLibrary.get_engine_version()
        # Plugin manager view; no asset-path query (it logs an error when the root is not mounted).
        lib = getattr(unreal, "PluginBlueprintLibrary", None)
        if lib is not None and hasattr(lib, "get_enabled_plugin_names"):
            result["plugin_enabled"] = "DialogVoiceTools" in [str(n) for n in lib.get_enabled_plugin_names()]
        if lib is not None and hasattr(lib, "get_plugin_mounted_asset_path"):
            result["mounted_as"] = str(lib.get_plugin_mounted_asset_path("DialogVoiceTools")) or None
    return result


def write(result):
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    path = SAVED_DIR / "env.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    log.info("env report: " + str(path))
    return path
