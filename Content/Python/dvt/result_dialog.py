"""Native result dialogs for commands launched from the dialog asset menu."""
from . import progress

TITLES = {
    "check": "Check Dialog",
    "check_lip_donors": "Check Lip Sync Donors",
    "build_voiceover": "Build Voiceover",
    "build_lip_sync": "Build Lip Sync",
    "configure_lip_donors": "Configure Lip Sync Donors",
    "cleanup": "Clean Up Deleted Phrases",
}


def notify(title, message, *, success, cancelled=False):
    import unreal

    category_name = "INFO" if cancelled else "SUCCESS" if success else "ERROR"
    category = getattr(unreal.AppMsgCategory, category_name)
    unreal.EditorDialog.show_message(title, message, unreal.AppMsgType.OK,
                                     message_category=category)


def show_result(command, args, code, report):
    success = code == 0
    cancelled = code == progress.CANCELLED
    if success and command == "configure_lip_donors":
        # The configuration form reports its own result, and can be cancelled.
        return
    title = TITLES[command] + (" — Cancelled" if cancelled else " — Completed" if success else " — Failed")
    lines = [" / ".join(args[:2]), *report["summary"]]
    if not success and not cancelled:
        errors = list(dict.fromkeys(report["errors"]))
        if errors:
            details = "\n".join(errors[:10])
            if len(details) > 1800 or len(errors) > 10:
                details = details[:1800] + "\n…"
            lines.extend(["", details])
        lines.extend(["", "See Output Log for full details."])
    notify(title, "\n".join(lines), success=success, cancelled=cancelled)
