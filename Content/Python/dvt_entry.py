"""DialogVoiceTools command entry point.

In Zone Kit (Output Log -> Cmd):
    py "<plugin>/Content/Python/dvt_entry.py" version
    py "<plugin>/Content/Python/dvt_entry.py" env
Outside the editor (for tests): python dvt_entry.py version
If Kit put <plugin>/Content/Python on sys.path, `import dvt_entry` works too.
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# Snapshot before our fallback: which sys.path entries for this plugin did Kit (or `py`) add itself?
# The plugin may be installed as a junction under a subst drive, so compare by name, not by resolved path.
PLUGIN_PATHS_BEFORE_ENTRY = [str(p) for p in sys.path
                             if p and str(p).replace("\\", "/").rstrip("/").lower().endswith("dialogvoicetools/content/python")]
if not PLUGIN_PATHS_BEFORE_ENTRY:  # fallback when Kit did not add Content/Python of the plugin
    sys.path.insert(0, str(_HERE))

import dvt  # noqa: E402
from dvt import env, log, progress  # noqa: E402

COMMANDS = {}
PROGRESS_STEPS = {"check": 1, "check_lip_donors": 1, "build_voiceover": 3, "build_lip_sync": 5}


def command(fn):
    COMMANDS[fn.__name__.rstrip("_")] = fn
    return fn


@command
def version(args, source):
    log.info("DialogVoiceTools " + dvt.__version__ + " at " + str(dvt.PLUGIN_DIR))
    return 0


@command
def env_(args, source):
    result = env.report(source)
    result["plugin_paths_before_entry"] = PLUGIN_PATHS_BEFORE_ENTRY
    for key, value in result.items():
        log.info("  %s: %s" % (key, value))
    env.write(result)
    return 0


@command
def inspect(args, source):
    if len(args) not in (2, 3):
        log.error("usage: inspect MOD DIALOG_SID [WwiseLanguage]")
        return 2
    from dvt import inspection
    return inspection.run(*args)


@command
def check(args, source):
    if len(args) < 2:
        log.error("usage: check MOD DIALOG_SID [WwiseLanguage ...]")
        return 2
    from dvt import voice_check
    languages, partial = _language_options(args[2:], ["English(US)"])
    return voice_check.run(args[0], args[1], languages, partial)


def _language_options(options, defaults):
    partial = "--partial" in options
    languages = [item for item in options if item != "--partial"] or defaults
    if partial and any(lang not in ("English(US)", "Ukrainian(UA)") for lang in languages):
        raise ValueError("Partial builds require English(US) or Ukrainian(UA)")
    return languages, partial


def _build_args(args, name):
    if len(args) < 2:
        log.error("usage: %s MOD DIALOG_SID [WwiseLanguage ...]" % name)
        return None
    if "unreal" not in sys.modules:
        log.error("Run %s inside Zone Kit." % name)
        return None
    options = args[2:]
    blueprint = None
    if options and options[0].startswith("/"):
        blueprint = options[0]
        options = options[1:]
    languages, partial = _language_options(options, ["English(US)", "Ukrainian(UA)"])
    return args[0], args[1], languages, blueprint, partial


@command
def configure_lip_donors(args, source):
    if len(args) != 2:
        log.error("usage: configure_lip_donors MOD DIALOG_SID")
        return 2
    if "unreal" not in sys.modules:
        log.error("Run configure_lip_donors inside Zone Kit.")
        return 2
    from dvt import donor_dialog
    return donor_dialog.configure(*args)


@command
def check_lip_donors(args, source):
    if len(args) != 2:
        log.error("usage: check_lip_donors MOD DIALOG_SID")
        return 2
    if "unreal" not in sys.modules:
        log.error("Run check_lip_donors inside Zone Kit.")
        return 2
    from dvt import lip_build
    return lip_build.check_donors(*args)


@command
def cleanup(args, source):
    if len(args) != 3 or "unreal" not in sys.modules:
        log.error("Run Clean Up Deleted Phrases from the Dialog Blueprint menu.")
        return 2
    from dvt import editor_build
    return editor_build.cleanup(*args)


@command
def build_voiceover(args, source):
    inputs = _build_args(args, "build_voiceover")
    if inputs is None:
        return 2
    from dvt import editor_build
    return editor_build.voiceover(*inputs)


@command
def build_lip_sync(args, source):
    inputs = _build_args(args, "build_lip_sync")
    if inputs is None:
        return 2
    from dvt import lip_build
    return lip_build.build(*inputs)


def main(argv=None, source="cli"):
    argv = list(sys.argv[1:] if argv is None else argv)
    name = argv[0] if argv else "version"
    fn = COMMANDS.get(name)
    if fn is None:
        log.error("unknown command %r; known: %s" % (name, ", ".join(sorted(COMMANDS))))
        return 2
    if source == "asset context menu" and "unreal" in sys.modules:
        from dvt import result_dialog
        if name in result_dialog.TITLES:
            with log.collect_result() as report:
                if name in PROGRESS_STEPS:
                    with progress.scope(PROGRESS_STEPS[name], result_dialog.TITLES[name], dialog=True):
                        code = _execute(fn, argv[1:], source, name)
                else:
                    code = _execute(fn, argv[1:], source, name)
            result_dialog.show_result(name, argv[1:], code, report)
            return code
    return _execute(fn, argv[1:], source, name)


def _execute(fn, args, source, name):
    try:
        return fn(args, source)
    except progress.Cancelled as exc:
        log.summary(str(exc))
        return progress.CANCELLED
    except Exception as exc:  # noqa: BLE001 - never let a tool error escape into the editor unreported
        import traceback
        log.error("%s failed: %s\n%s" % (name, exc, traceback.format_exc()))
        return 1


if __name__ == "__main__":
    code = main()
    if "unreal" not in sys.modules:
        sys.exit(code)
