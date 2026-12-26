"""Native Zone Kit dialog for per-dialog lip sync donor settings."""
import json
import tempfile
from pathlib import Path

import unreal

from . import dialog, face_animation, lip_build, log, result_dialog


# Reuse the registered UObject type when reloading the Python action in Zone Kit.
if "DvtLipDonorsForm" not in globals():
    @unreal.uclass()
    class DvtLipDonorsForm(unreal.Object):
        head_mesh = unreal.uproperty(str, meta={
            "DisplayName": "NPC Head Mesh",
            "Category": "Lip Sync Donors",
            "ToolTip": "Paste Copy Reference for the NPC head Skeletal Mesh. Clear both fields to reset to automatic donors.",
        })
        clips = unreal.uproperty(unreal.Array(str), meta={
            "DisplayName": "Donor Clips",
            "Category": "Lip Sync Donors",
            "ToolTip": "Paste one AnimSequence reference per entry. Leave empty for automatic search.",
        })


def _save(file, settings):
    if not settings:
        file.unlink(missing_ok=True)
        return
    config = {"speakers": {name: {"head_mesh": head, "clips": clips}
                           for name, (head, clips) in settings.items()}}
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent,
                                     suffix=".tmp", delete=False) as handle:
        staged = Path(handle.name)
        json.dump(config, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    try:
        staged.replace(file)
    finally:
        staged.unlink(missing_ok=True)


def configure(mod, sid):
    info = dialog.load_dialog(mod, sid)
    speakers = lip_build._speakers(info["phrases"])
    sid = info["sid"]
    file = face_animation.settings_path(mod, sid)
    try:
        settings = face_animation.read_settings(mod, sid, speakers)
    except RuntimeError as exc:
        result_dialog.notify("Invalid Lip Sync Donor Settings", str(exc), success=False)
        return 1
    for speaker in speakers:
        if not _configure_speaker(mod, sid, speaker, settings):
            return 0
    _save(file, settings)
    reset = not settings
    result_dialog.notify("Lip Sync Donors Reset" if reset else "Lip Sync Donors Saved",
                         "\n".join(f"{name}: {len(settings[name][1])} manual clips" if name in settings
                                   and settings[name][1] else f"{name}: automatic donor search"
                                   for name in speakers), success=True)
    return 0


def _configure_speaker(mod, sid, speaker, settings):
    form = unreal.new_object(DvtLipDonorsForm)
    head, clips = settings.get(speaker, (None, []))
    form.set_editor_property("head_mesh", head or "")
    form.set_editor_property("clips", clips or ["", ""])
    options = unreal.EditorDialogLibraryObjectDetailsViewOptions(
        show_object_name=False, allow_search=False, allow_resizing=True,
        min_width=760, min_height=310, value_column_width_ratio=0.76,
    )
    while unreal.EditorDialog.show_object_details_view(
        "Configure Lip Sync Donors — " + speaker, form, options
    ):
        try:
            head_reference = form.get_editor_property("head_mesh").strip()
            clips = list(dict.fromkeys(
                face_animation._asset_path(path)
                for path in form.get_editor_property("clips") if path.strip()
            ))
            if not head_reference:
                if clips:
                    raise ValueError("NPC Head Mesh is required when manual donor clips are specified.")
                settings.pop(speaker, None)
                return True
            head = face_animation._asset_path(head_reference)
            face_animation.palette(speaker, mod, sid, donor_settings=(head, clips))
            settings[speaker] = (head, clips)
        except (ValueError, RuntimeError, OSError) as exc:
            log.warning(str(exc))
            result_dialog.notify("Lip Sync Donors — Cannot Save", str(exc), success=False)
            continue
        return True
    return False
