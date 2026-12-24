"""Run by Zone Kit at editor start if it puts this plugin's Content/Python on sys.path.

Adds the Tools entry and the dialog asset context action.
dvt.INIT_DONE lets `dvt_entry.py env` tell whether this file ran.
"""


def _register_menu():
    import unreal
    menus = unreal.ToolMenus.get()
    menu = None
    for name in ("LevelEditor.MainMenu.Tools", "MainFrame.MainMenu.Tools"):
        menu = menus.find_menu(name)
        if menu is not None:
            break
    if menu is None:
        unreal.log_warning("DVT: Tools menu not found, menu entry skipped")
        return None
    entry = unreal.ToolMenuEntry(name="DialogVoiceTools", type=unreal.MultiBlockType.MENU_ENTRY)
    entry.set_label("Dialog Voice Tools")
    entry.set_tool_tip("DialogVoiceTools: environment check (skeleton)")
    entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "",
                             "import dvt_entry; dvt_entry.main(['env'], source='menu')")
    menu.add_menu_entry("Python", entry)
    menus.refresh_all_widgets()
    return name


try:
    import unreal
    import dvt
    found = _register_menu()
    dvt.INIT_DONE = True
    unreal.log("DVT: init_unreal ran, DialogVoiceTools %s from %s, menu %s" % (dvt.__version__, dvt.PLUGIN_DIR, found))
    try:
        from dvt import editor_menu
        editor_menu.register()
    except Exception as exc:
        unreal.log_error("DVT: dialog context menu registration failed: %r" % (exc,))
except Exception as _exc:  # noqa: BLE001
    try:
        import unreal
        unreal.log_error("DVT: init_unreal failed: %r" % (_exc,))
    except Exception:  # noqa: BLE001
        pass
