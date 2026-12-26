"""Write dialog runtime data through Zone Kit's editor APIs."""
import unreal

from . import inspection, log, paths, progress, voice_check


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
    for row in rows:
        progress.checkpoint()
        asset = unreal.load_asset(row["asset"])
        if asset is None or asset.get_class().get_name() != "AkAudioEvent":
            raise RuntimeError("Expected AkAudioEvent: " + row["asset"])
        row["event_path"] = asset.get_path_name()
    log.info("Build preflight passed (%d phrases) for %s." % (len(rows), sid))
    return blueprint, content, rows


class RuntimeTable:
    def __init__(self, blueprint, content, kind, property_name):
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
    for row in rows:
        progress.checkpoint()
        key = unreal.Name(row["phrase"]["sid"])
        value = unreal.SoftObjectPath(row["event_path"])
        old = payload.get(key)
        if old is None or old.export_text() in ("None", '""'):
            added += 1
        elif old.export_text() != value.export_text():
            raise RuntimeError("Existing Voiceover assignment differs for " + str(key))
        payload[key] = value
    progress.step("Saving and verifying Voiceover")
    table.save(payload)
    saved = inspection.bindings(table.file)
    if len(saved) != len(payload) or any(saved.get(row["phrase"]["sid"]) != row["event"] for row in rows):
        raise RuntimeError("Saved Voiceover failed verification: " + table.package)
    log.summary("Voiceover saved and verified: %d phrases processed, %d bindings in the table.\n"
                "New bindings: %d. Existing bindings processed: %d.\n"
                "Languages checked: %s." % (len(rows), len(saved), added, len(rows) - added, ", ".join(languages)))
    log.info("Voiceover table: " + table.package)
    return 0
