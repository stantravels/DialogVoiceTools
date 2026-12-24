"""Content Browser action for checking a mod's DialogBlueprint."""
import unreal

from . import log, paths


def _selected_dialog(context):
    browser = unreal.ToolMenus.find_context(context, unreal.ContentBrowserAssetContextMenuContext)
    if browser is None:
        return None
    assets = browser.selected_assets
    if len(assets) != 1:
        return None
    asset = assets[0]
    if str(asset.asset_class_path.asset_name) != "DialogBlueprint":
        return None
    mod, _, _ = str(asset.package_name).lstrip("/").partition("/")
    if not paths.mod_dir(mod).is_dir():
        return None
    return asset, mod


# Keep the existing UObject type when refreshing the menu from Python.
if "DvtDialogEntry" not in globals():
    @unreal.uclass()
    class DvtDialogEntry(unreal.ToolMenuEntryScript):
        command_name = unreal.uproperty(str)

        @unreal.ufunction(override=True)
        def is_visible(self, context):
            return _selected_dialog(context) is not None

        @unreal.ufunction(override=True)
        def execute(self, context):
            selection = _selected_dialog(context)
            if selection is None:
                return
            asset, mod = selection
            blueprint = asset.get_asset()
            config_sid = blueprint.get_config_sid() if blueprint is not None else None
            sid = str(config_sid) if config_sid is not None else ""
            if not sid or sid == "None":
                from . import result_dialog
                message = "Cannot get dialog config SID for %s" % asset.package_name
                log.error(message)
                result_dialog.notify("Dialog Voice Tools — Failed", message, success=False)
                return

            import dvt_entry
            command = self.get_editor_property("command_name")
            args = [command, mod, sid]
            if command.startswith("build_"):
                args.append(blueprint.get_path_name())
            dvt_entry.main(args, source="asset context menu")


def register():
    menu_name = "ContentBrowser.AssetContextMenu"
    menus = unreal.ToolMenus.get()
    menu = menus.extend_menu(menu_name)
    section = "GetAssetActions"
    menus.remove_section(menu_name, "DvtBuildActions")
    for command, name, label, tip in (
        ("check", "DvtCheckDialog", "Check Dialog", "Check English voice sources (DVT:)."),
        ("configure_lip_donors", "DvtConfigureLipDonors", "Configure Lip Sync Donors", "Select the NPC head mesh and donor clips, validate and save."),
        ("check_lip_donors", "DvtCheckLipDonors", "Check Lip Sync Donors", "Check the selected facial clips and head Skeleton."),
        ("build_voiceover", "DvtBuildVoiceover", "Build Voiceover", "Verify and assign the dialog's Wwise events."),
        ("build_lip_sync", "DvtBuildLipSync", "Build Lip Sync", "Verify and build localized NPC facial animations."),
    ):
        entry = DvtDialogEntry()
        entry.set_editor_property("command_name", command)
        menus.remove_entry(menu_name, section, name)
        entry.init_entry("DialogVoiceTools", menu_name, section,
                         name, "Dialog Voice Tools: " + label, tip)
        entry.register_menu_entry()
    separator_name = "DvtBuildSeparator"
    menus.remove_entry(menu_name, section, separator_name)
    visibility = DvtDialogEntry()
    visibility.init_entry("DialogVoiceTools", menu_name, section, separator_name, "", "")
    separator = unreal.ToolMenuEntry(
        name=separator_name,
        type=unreal.MultiBlockType.SEPARATOR,
        insert_position=unreal.ToolMenuInsert("DvtBuildVoiceover", unreal.ToolMenuInsertType.BEFORE),
        script_object=visibility,
    )
    menu.add_menu_entry(section, separator)
    menus.refresh_all_widgets()
