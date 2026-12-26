"""Validate the complete SID-to-event mapping before creating Voiceover."""
import json
import math
import struct
from collections import defaultdict
from time import perf_counter

from . import audio, dialog, log, paths, progress, wwise_read


def _bank_duration(project, sid, language):
    """Only compare fixed-duration events from the matching localized Windows bank."""
    relative = f"GeneratedSoundBanks/Windows/Event/{language}/{sid}.json"
    for base in (paths.stalker2_root() / "S2_WwiseProject", project.parent):
        path = base / relative
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            events = [event for bank in data["SoundBanksInfo"]["SoundBanks"]
                      if bank.get("Language") == language for event in bank.get("Events", [])
                      if event.get("Name") == sid]
            if len(events) != 1 or events[0].get("DurationType") != "OneShot":
                return None
            low, high = float(events[0]["DurationMin"]), float(events[0]["DurationMax"])
            if low == high and math.isfinite(low) and low > 0:
                return low
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            log.warning("Cannot read SoundBank duration: " + str(path))
        return None
    return None


def _read_sources(event, languages, skipped):
    sources, errors = {}, []
    for language in languages:
        path = event["files"].get(language)
        if language in event["duplicate_languages"]:
            errors.append("multiple Wwise sources for " + language)
        elif skipped is not None and not path:
            skipped.append(language)
        elif not path:
            errors.append("no Wwise source WAV for " + language)
        else:
            try:
                seconds = audio.duration(path)
                if seconds <= 0:
                    raise ValueError("empty WAV")
            except FileNotFoundError as exc:
                if skipped is None:
                    errors.append("cannot read %s WAV %s (%s)" % (language, path, exc))
                else:
                    skipped.append(language)
            except (OSError, ValueError, struct.error) as exc:
                errors.append("cannot read %s WAV %s (%s)" % (language, path, exc))
            else:
                sources[language] = {"path": path, "seconds": seconds}
    return sources, errors


def validate(mod, sid, languages, partial=False):
    """Return checked rows and blocking errors. Callers must require zero errors before writing."""
    with progress.scope(4, "Checking dialog"):
        return _validate(mod, sid, languages, partial)


def _validate(mod, sid, languages, partial=False):
    started = perf_counter()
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
    reading = perf_counter()
    for event in wwise_read.voice_events(project, names, strict=True):
        events[event["name"]].append(event)
    scanning = perf_counter()
    progress.step("Finding imported audio events")
    assets = wwise_read.ue_event_assets(paths.mod_dir(mod) / "Content")
    checking = perf_counter()

    rows, errors, skipped, mismatches = [], [], [], []
    progress.step("Checking phrase matches and localized WAV files")
    for phrase in info["phrases"]:
        progress.checkpoint()
        name = phrase["sid"]
        matches = events[name]
        if partial and not matches and not assets.get(name):
            skipped.append(f"{name} | missing Wwise event")
            continue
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
            missing = [] if partial else None
            sources, source_errors = _read_sources(event, languages, missing)
            if missing:
                skipped.append(f"{name} | missing WAV: {', '.join(missing)}")
            problems.extend(source_errors)
        if problems:
            errors.extend("%s | %s" % (name, problem) for problem in problems)
        elif sources:
            for language, source in sources.items():
                duration = _bank_duration(project, name, language)
                if duration is not None and abs(duration - source["seconds"]) > 0.05:
                    mismatches.append(f"{name} / {language} | WAV {source['seconds']:.3f}s, bank {duration:.3f}s")
            rows.append({"phrase": phrase, "event": event["name"], "asset": imported[0], "sources": sources})
    if mismatches:
        for message in mismatches:
            log.warning("Duration mismatch: " + message)
        log.summary(f"WAV / SoundBank duration mismatches: {len(mismatches)}. See Output Log.")
    if skipped:
        for item in skipped:
            log.warning("Skipped: " + item)
        preview = "\n".join(skipped[:10])
        if len(skipped) > 10:
            preview += "\nSee Output Log for the full list."
        log.summary(f"Skipped phrases or languages: {len(skipped)}. Existing bindings are retained.\n{preview}")
    finished = perf_counter()
    log.info("Validation timing for %s / %s (seconds) | dialog %.2f | Wwise %.2f | "
             "imported events %.2f | phrase matches and WAV %.2f | total %.2f"
             % (mod, sid, reading - started, scanning - reading, checking - scanning,
                finished - checking, finished - started))
    return rows, errors


def run(mod, sid, languages, partial=False):
    progress.step("Checking Wwise events and source audio")
    log.info("%s / %s | matching Wwise Event names to generated phrase SIDs from CFG | %s"
             % (mod, sid, ", ".join(languages)))
    rows, errors = validate(mod, sid, languages, partial)
    for row in rows:
        sources = ", ".join("%s %.3f s" % (lang, source["seconds"]) for lang, source in row["sources"].items())
        log.info("%s | %s | %s" % (row["phrase"]["sid"], row["asset"], sources))
    for error in errors:
        log.error(error)
    counts = ", ".join(f"{lang}: {sum(lang in row['sources'] for row in rows)}" for lang in languages)
    log.summary("Matched phrases: %d. WAV files verified by language: %s." % (len(rows), counts))
    if errors:
        log.summary("Blocking issues: %d." % len(errors))
        log.error("Voice check failed. Fix the errors before building.")
        return 1
    log.info("Voice check passed (%d phrases)." % len(rows))
    return 0
