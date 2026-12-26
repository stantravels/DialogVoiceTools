"""Write dialog runtime data through Zone Kit's editor APIs."""
import shutil
import tempfile
from pathlib import Path

import unreal

from . import dialog, inspection, log, paths, progress, voice_check


def backup_files(mod, sid, files, category="table-backups"):
    base = paths.output_dir(mod, sid) / category
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="backup-", dir=base))
    for file in files:
        for suffix in (".uasset", ".uexp", ".ubulk"):
            source = file.with_suffix(suffix)
            if suffix == ".uasset" or source.is_file():
                shutil.copy2(source, folder / source.name)
    log.info("Backup: " + str(folder))
    return folder


def confirm_changes(title, changes):
    for change in changes:
        log.info(change)
    preview = "\n".join(changes[:8])
    if len(changes) > 8:
        preview += f"\n{len(changes) - 8} more. See Output Log for the full list."
    answer = unreal.EditorDialog.show_message(title, preview, unreal.AppMsgType.YES_NO,
                                              default_value=unreal.AppReturnType.NO)
    if answer != unreal.AppReturnType.YES:
        raise progress.Cancelled("Changes cancelled.")


def prepare(mod, sid, languages, blueprint_path=None, partial=False):
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("Stop PIE before building")
    rows, errors = voice_check.validate(mod, sid, languages, partial)
    if not rows and not errors:
        errors.append("No voiced phrases to build.")
    if errors:
        log.summary("Validated phrases: %d. Blocking issues: %d." % (len(rows), len(errors)))
        for error in errors:
            log.error(error)
        raise RuntimeError("Voice check failed; no build assets were written")

    blueprint, content = resolve_dialog(mod, sid, blueprint_path)
    for row in rows:
        progress.checkpoint()
        asset = unreal.load_asset(row["asset"])
        if asset is None or asset.get_class().get_name() != "AkAudioEvent":
            raise RuntimeError("Expected AkAudioEvent: " + row["asset"])
        row["event_path"] = asset.get_path_name()
    log.info("Build preflight passed (%d phrases) for %s." % (len(rows), sid))
    return blueprint, content, rows


def resolve_dialog(mod, sid, blueprint_path):
    content = paths.mod_dir(mod) / "Content"
    if blueprint_path is None:
        files = list(content.rglob(sid + ".uasset"))
        if len(files) != 1:
            raise RuntimeError("Expected one dialog blueprint named " + sid)
        blueprint_path = "/%s/%s" % (mod, files[0].relative_to(content).with_suffix("").as_posix())
    blueprint = unreal.load_asset(blueprint_path)
    if (blueprint is None or blueprint.get_class().get_name() != "DialogBlueprint"
            or str(blueprint.get_config_sid()) != sid or not blueprint.get_path_name().startswith("/" + mod + "/")):
        raise RuntimeError("Unexpected dialog blueprint: " + blueprint_path)
    return blueprint, content


def cleanup(mod, sid, blueprint_path):
    """Remove obsolete rows first, then offer a separate, guarded cleanup of generated clips."""
    from . import face_animation, lip_build

    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("Stop PIE before cleaning up.")
    blueprint, content = resolve_dialog(mod, sid, blueprint_path)
    if not sid or Path(sid).name != sid or sid in (".", ".."):
        raise RuntimeError("Invalid dialog SID for cleanup.")
    dirty = {p.get_path_name() for p in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    if blueprint.get_path_name().split(".")[0] in dirty:
        raise RuntimeError("Save the dialog before cleaning up.")
    phrases = dialog.load_dialog(mod, sid)["phrases"]
    if not phrases:
        raise RuntimeError("No saved dialog phrases. Save the dialog before cleaning up.")
    active = {p["sid"].casefold() for p in phrases}
    tables = [
        (RuntimeTable(blueprint, content, "Voiceover", "assets"), inspection.bindings),
        (RuntimeTable(blueprint, content, "FaceAnimation", "voice_localized_assets_container"),
         inspection.face_bindings),
    ]
    changes, updates = [], []
    for table, read in tables:
        if not table.file.is_file():
            continue
        values = table.values()
        saved = read(table.file)
        if set(saved) != {str(key) for key in values}:
            raise RuntimeError("Saved table differs from the editor map: " + table.package)
        obsolete = [key for key in values if str(key).casefold() not in active]
        if obsolete:
            changes.extend(f"{table.kind} | {key}" for key in obsolete)
            expected = {k: v for k, v in saved.items() if k.casefold() in active}
            if read is inspection.face_bindings:
                # The editor may expose only one locale. Rebuild from the complete saved map.
                payload = lip_build._entries({}, lip_build.saved_slots(expected))
            else:
                payload = {k: v for k, v in values.items() if k not in obsolete}
            updates.append((table, read, payload, expected))
    if updates:
        confirm_changes("Remove bindings for deleted phrases?", changes)
        for table, read, payload, expected in updates:
            table.save(payload)
            if read(table.file) != expected:
                raise RuntimeError("Saved table failed verification: " + table.package)
    log.summary(f"Removed obsolete rows: {len(changes)}.")
    folder = content / "Animations/Face/DVT" / sid
    candidates = []
    assets = unreal.EditorAssetLibrary
    for file in sorted(folder.glob("AS_FAC_*.uasset")):
        prefix = next((p for p in ("AS_FAC_EN_", "AS_FAC_UK_") if file.name.startswith(p)), None)
        if not prefix or file.stem[len(prefix):].casefold() in active:
            continue
        package = f"/{mod}/" + file.relative_to(content).with_suffix("").as_posix()
        if package in dirty:
            log.warning("Skipping unsaved clip: " + package)
            continue
        clip = unreal.load_asset(package)
        if (not isinstance(clip, unreal.AnimSequence) or clip.get_path_name().split(".")[0] != package
                or not face_animation.is_generated(clip)):
            continue
        if assets.find_package_referencers_for_asset(package, True):
            log.info("Still referenced: " + package)
            continue
        candidates.append((file, package, clip))
    if not candidates:
        log.summary("No unreferenced generated clips for deleted phrases.")
        return 0
    size = sum(file.stat().st_size for file, _, _ in candidates) / 1024**2
    confirm_changes(f"Delete {len(candidates)} unused generated clips ({size:.1f} MiB)?",
                    [package for _, package, _ in candidates])
    backup_files(mod, sid, [file for file, _, _ in candidates], "lip-sync-backups")
    removed = 0
    for _, package, clip in candidates:
        if assets.find_package_referencers_for_asset(package, True):
            continue
        if not assets.delete_loaded_asset(clip):
            raise RuntimeError(f"Could not remove {package}. Removed so far: {removed}.")
        removed += 1
    log.summary(f"Removed generated clips: {removed}.")
    return 0


class RuntimeTable:
    def __init__(self, blueprint, content, kind, property_name):
        self.mod = content.parent.name
        self.sid = str(blueprint.get_config_sid())
        self.api = unreal.DialogEditorFunctionLibrary
        self.blueprint = unreal.SoftObjectPath(blueprint.get_path_name())
        self.kind = unreal.Name(kind)
        self.prop = property_name
        expected = str(self.api.get_dialog_runtime_data_default_path(self.blueprint, self.kind))
        self.package = expected.split(".")[0]
        prefix = "/" + content.parent.name + "/"
        if not self.package.startswith(prefix):
            raise RuntimeError("Runtime data path is outside the target mod: " + expected)
        self.file = (content / self.package[len(prefix):]).with_suffix(".uasset")
        if self.package in {p.get_path_name() for p in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}:
            raise RuntimeError("Save or revert the dirty runtime table first: " + self.package)
        exists = self.file.is_file() or unreal.EditorAssetLibrary.does_asset_exist(self.package)
        self.asset = unreal.load_asset(self.package) if exists else None
        self.container = self._container() if exists else None

    def _container(self):
        asset = self.asset
        if (asset is None or asset.get_class().get_name() != "DialogRuntimeData"
                or str(self.kind) not in str(asset.get_editor_property("asset_type"))
                or asset.get_path_name().split(".")[0] != self.package):
            raise RuntimeError("Unexpected runtime table: " + self.package)
        container = asset.get_editor_property("asset_container")
        if container is None or not container.get_path_name().startswith(asset.get_path_name() + ":"):
            raise RuntimeError("Runtime table does not own its container: " + self.package)
        return container

    def values(self):
        return {} if self.container is None else dict(self.container.get_editor_property(self.prop))

    def save(self, payload):
        expected = {str(key): value.export_text() for key, value in payload.items()}
        if self.container is None:
            self.asset = self.api.create_dialog_runtime_data_by_dialog_blueprint(self.blueprint, self.kind)
            self.container = self._container()
        before = self.values()
        if expected == {str(key): value.export_text() for key, value in before.items()} and self.file.is_file():
            return
        if self.file.is_file():
            backup_files(self.mod, self.sid, [self.file])
        self.asset.modify()
        self.container.modify()
        try:
            self.container.set_editor_property(self.prop, payload)
            actual = {str(key): value.export_text() for key, value in self.values().items()}
            if actual != expected:
                raise RuntimeError("Runtime table verification failed before save: " + self.package)
            if not unreal.EditorAssetLibrary.save_loaded_asset(self.asset, False):
                raise RuntimeError("Cannot save " + self.package)
        except Exception:
            self.container.set_editor_property(self.prop, before)
            raise


def voiceover(mod, sid, languages, blueprint_path=None, partial=False):
    progress.step("Checking Wwise events and source audio")
    blueprint, content, rows = prepare(mod, sid, languages, blueprint_path, partial)
    progress.step("Preparing Voiceover bindings")
    table = RuntimeTable(blueprint, content, "Voiceover", "assets")
    payload = table.values()
    if table.file.is_file() and len(inspection.bindings(table.file)) != len(payload):
        raise RuntimeError("Saved Voiceover differs from the editor map: " + table.package)
    added = 0
    changes = []
    for row in rows:
        progress.checkpoint()
        key = unreal.Name(row["phrase"]["sid"])
        value = unreal.SoftObjectPath(row["event_path"])
        old = payload.get(key)
        if old is None or old.export_text() in ("None", '""'):
            added += 1
        elif old.export_text() != value.export_text():
            changes.append(f"{key}\n{old.export_text()} -> {value.export_text()}")
        payload[key] = value
    if changes:
        confirm_changes("Replace Voiceover bindings?", changes)
    progress.step("Saving and verifying Voiceover")
    table.save(payload)
    saved = inspection.bindings(table.file)
    if len(saved) != len(payload) or any(saved.get(row["phrase"]["sid"]) != row["event"] for row in rows):
        raise RuntimeError("Saved Voiceover failed verification: " + table.package)
    if changes:
        log.summary(f"Replaced bindings: {len(changes)}.")
    log.summary("Voiceover saved and verified: %d phrases processed, %d bindings in the table.\n"
                "New bindings: %d. Existing bindings processed: %d.\n"
                "Languages checked: %s." % (len(rows), len(saved), added, len(rows) - added - len(changes),
                                             ", ".join(languages)))
    log.info("Voiceover table: " + table.package)
    return 0
