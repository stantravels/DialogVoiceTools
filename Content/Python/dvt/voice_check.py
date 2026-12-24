"""Validate the complete SID-to-event mapping before creating Voiceover."""
import struct
from collections import defaultdict

from . import audio, dialog, log, paths, progress, wwise_read


def _read_sources(event, languages):
    sources, errors = {}, []
    for language in languages:
        path = event["files"].get(language)
        if language in event["duplicate_languages"]:
            errors.append("multiple Wwise sources for " + language)
        elif not path:
            errors.append("no Wwise source WAV for " + language)
        else:
            try:
                seconds = audio.duration(path)
                if seconds <= 0:
                    raise ValueError("empty WAV")
            except (OSError, ValueError, struct.error) as exc:
                errors.append("cannot read %s WAV %s (%s)" % (language, path, exc))
            else:
                sources[language] = {"path": path, "seconds": seconds}
    return sources, errors


def validate(mod, sid, languages):
    """Return checked rows and blocking errors. Callers must require zero errors before writing."""
    with progress.scope(4, "Checking dialog"):
        return _validate(mod, sid, languages)


def _validate(mod, sid, languages):
    progress.step("Reading saved dialog")
    info = dialog.load_dialog(mod, sid)
    if not info["phrases"]:
        return [], ["no phrases found in the saved dialog CFG"]
    project = paths.wwise_project(mod)
    if project is None:
        return [], ["no Wwise project found for mod " + mod]

    names = {phrase["sid"] for phrase in info["phrases"]}
    events = defaultdict(list)
    progress.step("Reading Wwise project")
    for event in wwise_read.voice_events(project, names, strict=True):
        events[event["name"]].append(event)
    progress.step("Finding imported audio events")
    assets = wwise_read.ue_event_assets(paths.mod_dir(mod) / "Content")

    rows, errors = [], []
    progress.step("Checking phrase matches and localized WAV files")
    for phrase in info["phrases"]:
        progress.checkpoint()
        name = phrase["sid"]
        matches = events[name]
        if len(matches) != 1:
            reason = "expected exactly one Wwise Event named %r (generated phrase SID from CFG), found %d" % (
                name, len(matches)
            )
            errors.append("%s | %s" % (name, reason))
            continue

        event = matches[0]
        problems = list(event["problems"])
        imported = assets.get(name, [])
        if len(imported) != 1:
            problems.append("expected exactly one imported AkAudioEvent package named %r, found %d"
                            % (name, len(imported)))
        sources = {}
        if not event["problems"]:
            sources, source_errors = _read_sources(event, languages)
            problems.extend(source_errors)
        if problems:
            errors.extend("%s | %s" % (name, problem) for problem in problems)
        else:
            rows.append({"phrase": phrase, "event": event["name"], "asset": imported[0], "sources": sources})
    return rows, errors


def run(mod, sid, languages):
    progress.step("Checking Wwise events and source audio")
    log.info("%s / %s | matching Wwise Event names to generated phrase SIDs from CFG | %s"
             % (mod, sid, ", ".join(languages)))
    rows, errors = validate(mod, sid, languages)
    for row in rows:
        sources = ", ".join("%s %.3f s" % (lang, source["seconds"]) for lang, source in row["sources"].items())
        log.info("%s | %s | %s" % (row["phrase"]["sid"], row["asset"], sources))
    for error in errors:
        log.error(error)
    log.summary("Matched phrases: %d. Languages checked: %s." % (len(rows), ", ".join(languages)))
    if errors:
        log.summary("Blocking issues: %d." % len(errors))
        log.error("Voice check failed. Fix the errors before building.")
        return 1
    log.info("Voice check passed (%d phrases)." % len(rows))
    return 0
