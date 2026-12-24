"""Locations: Stalker2 project root, mods, a mod's game data, Wwise project and output folders."""
import os
from pathlib import Path

DEFAULT_ROOT = Path("C:/Games/STALKER2MODSDKClosedBetaM/Stalker2")


def stalker2_root(explicit=None):
    """Zone Kit project folder (the one with Mods/ and Plugins/)."""
    if explicit:
        return Path(explicit)
    try:
        import unreal
        return Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    except ImportError:
        pass
    env = os.environ.get("DVT_STALKER2_ROOT")
    if env:
        return Path(env)
    # plugin installed as <root>/Plugins/DialogVoiceTools (path not resolved, junctions kept)
    here = Path(os.path.abspath(__file__))
    for parent in here.parents:
        if (parent / "Mods").is_dir() and (parent / "Plugins").is_dir():
            return parent
    return DEFAULT_ROOT


def mods_dir(root=None):
    return stalker2_root(root) / "Mods"


def list_mods(root=None):
    """Mods that have game data (Content/GameLite/ModGameData/<Mod>)."""
    result = []
    base = mods_dir(root)
    if not base.is_dir():
        return result
    for child in sorted(base.iterdir()):
        data = child / "Content" / "GameLite" / "ModGameData"
        if child.is_dir() and data.is_dir():
            result.append(child.name)
    return result


def mod_dir(mod, root=None):
    return mods_dir(root) / mod


def game_data_dirs(mod, root=None):
    """Content/GameLite/ModGameData/<X> folders of a mod (normally X == mod)."""
    base = mod_dir(mod, root) / "Content" / "GameLite" / "ModGameData"
    if not base.is_dir():
        return []
    preferred = base / mod
    others = [d for d in sorted(base.iterdir()) if d.is_dir() and d != preferred]
    return ([preferred] if preferred.is_dir() else []) + others


def wwise_project(mod, root=None):
    found = sorted((mod_dir(mod, root)).glob("*/*.wproj"))
    return found[0] if found else None


def output_dir(mod, dialog):
    """Reports and caches. Inside the plugin's Saved/ until writing into mods is enabled."""
    from . import SAVED_DIR
    return SAVED_DIR / mod / dialog
