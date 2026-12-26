"""Build and assign localized face animations for the dialog's speaking NPCs."""
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

import unreal

from . import dialog, editor_build, face_animation, inspection, lip_cues, log, paths, progress, texttool, wwise_read
from .dialog import PLAYER


@dataclass(frozen=True)
class Job:
    phrase: str
    speaker: str
    language: str
    source: dict
    transcript: str
    package: str
    signature: str
    clip: object
    needs_build: bool

    @property
    def object_path(self):
        return self.package + "." + self.package.rsplit("/", 1)[-1]


def _enum(language):
    name = wwise_read.WWISE_TO_TABLE_LANGUAGE.get(language)
    if name is None:
        raise RuntimeError("No FaceAnimation locale for Wwise language " + language)
    return getattr(unreal.LocalizationLanguage, name.upper())


def _speakers(phrases):
    speakers = list(dict.fromkeys(p["speaker"] for p in phrases if p["speaker"] != PLAYER))
    if not speakers:
        raise RuntimeError("No speaking NPC found in the dialog.")
    return speakers


def check_donors(mod, sid):
    progress.step("Checking and sampling facial donors")
    info = dialog.load_dialog(mod, sid)
    speakers = _speakers(info["phrases"])
    settings = face_animation.read_settings(mod, info["sid"], speakers)
    for speaker in speakers:
        progress.checkpoint()
        face_animation.palette(speaker, mod, info["sid"], settings.get(speaker, (None, [])))
        log.info("Lip sync donor check passed for " + speaker)
    return 0


def _entries(existing, slots):
    result = {key: value.copy() for key, value in existing.items()}
    for sid, assets in slots.items():
        key = unreal.Name(sid)
        phrase = result[key] if key in result else unreal.VoiceTypeToLocalizedAssets()
        variants = dict(phrase.get_editor_property("localized_assets_container"))
        voice = unreal.Name("None")
        localized = variants[voice].copy() if voice in variants else unreal.LocalizedAssets()
        languages = dict(localized.get_editor_property("assets_container"))
        for language, target in assets.items():
            path = unreal.SoftObjectPath(target)
            lang_key = _enum(language)
            old = languages.get(lang_key)
            if old is not None and old.export_text() not in ("None", '""', path.export_text()):
                raise RuntimeError("Existing FaceAnimation assignment differs for %s / %s" % (sid, language))
            languages[lang_key] = path
        localized.set_editor_property("assets_container", languages)
        variants[voice] = localized
        phrase.set_editor_property("localized_assets_container", variants)
        result[key] = phrase
    return result


def saved_slots(saved):
    locales = {locale: language for language, locale in wwise_read.WWISE_TO_TABLE_LANGUAGE.items()}
    return {sid: {locales[locale]: path for locale, path in row.items()} for sid, row in saved.items()}


def _table_update(table, slots):
    """Keep already assigned paths without round-tripping Unreal's Python map."""
    language_names = wwise_read.WWISE_TO_TABLE_LANGUAGE
    expected = {sid: {language_names[language]: path for language, path in row.items()}
                for sid, row in slots.items()}
    if not table.file.is_file():
        return _entries(table.values(), slots), expected
    saved = inspection.face_bindings(table.file)
    if all(saved.get(sid, {}).get(language) == path
           for sid, row in expected.items() for language, path in row.items()):
        return None, saved
    # The saved package is authoritative. Some saved maps are incomplete in Python after restart.
    original = saved_slots(saved)
    conflicts = [f"{sid} / {language}\n{saved[sid][language]} -> {target}"
                 for sid, row in expected.items() for language, target in row.items()
                 if language in saved.get(sid, {}) and saved[sid][language] != target]
    if conflicts:
        editor_build.confirm_changes("Replace FaceAnimation bindings?", conflicts)
        log.summary(f"Approved replacements: {len(conflicts)}.")
    merged = {sid: saved.get(sid, {}) | expected.get(sid, {}) for sid in saved.keys() | expected.keys()}
    for sid, row in slots.items():
        original.setdefault(sid, {}).update(row)
    payload = _entries({}, original)
    return payload, merged


def _plan(mod, sid, content, rows, partial=False):
    languages_names = wwise_read.WWISE_TO_TABLE_LANGUAGE
    texts = {key: value for asset in texttool.find_topic_assets(content)
             for key, value in texttool.phrase_texts(asset).items()}
    if not texts and not partial:
        raise RuntimeError("No saved TextTool strings found")
    speakers = _speakers(row["phrase"] for row in rows)
    all_speakers = _speakers(dialog.load_dialog(mod, sid)["phrases"])
    settings = face_animation.read_settings(mod, sid, all_speakers)
    laughing = {row["phrase"]["speaker"] for row in rows
                if any(lip_cues.is_laugh(texts.get(row["phrase"]["text_sid"], {}).get(languages_names[lang], ""))
                       for lang in row["sources"])}
    faces = {}
    for speaker in speakers:
        progress.checkpoint()
        faces[speaker] = face_animation.palette(speaker, mod, sid, settings.get(speaker, (None, [])),
                                               laugh=speaker in laughing)
    base = "/%s/Animations/Face/DVT/%s" % (mod, sid)
    dirty = {p.get_path_name() for p in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    jobs = []
    for row in rows:
        phrase = row["phrase"]
        if phrase["speaker"] == PLAYER:
            continue
        face = faces[phrase["speaker"]]
        for language, source in row["sources"].items():
            progress.checkpoint()
            _enum(language)
            transcript = texts.get(phrase["text_sid"], {}).get(languages_names[language], "")
            if not transcript.strip():
                message = "No saved TextTool text for %s / %s" % (phrase["sid"], language)
                if partial:
                    log.summary("Skipped: " + message)
                    continue
                raise RuntimeError(message)
            tag = languages_names[language][:2].upper()
            name = "AS_FAC_%s_%s" % (tag, phrase["sid"])
            package = base + "/" + name
            data = hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest()
            version = "dvt-face-v2-laugh-sustained" if lip_cues.is_laugh(transcript) else "dvt-face-v2"
            if lip_cues.is_laugh(transcript) and any(key in face[2] for key in ("smile", "browsraise")):
                version = "dvt-face-v3-laugh-expression"
            if "[" in transcript and lip_cues.speech_text(transcript):
                version = "dvt-face-v3-mixed-speech"
            signature = hashlib.sha256(json.dumps(
                [version, data, transcript, language, face[-1]], ensure_ascii=False
            ).encode("utf-8")).hexdigest()
            clip, needs_build = face_animation.existing_clip(package, signature, face, source["seconds"], dirty)
            jobs.append(Job(phrase["sid"], phrase["speaker"], language, source, transcript,
                            package, signature, clip, needs_build))
    return faces, jobs


def _backup_updated_clips(mod, sid, content, pending):
    packages = [job.package for job in pending if job.clip is not None]
    if not packages:
        return
    files = []
    for package in packages:
        progress.checkpoint()
        local = content / package.removeprefix("/" + mod + "/")
        files.append(local.with_suffix(".uasset"))
    folder = editor_build.backup_files(mod, sid, files, "lip-sync-backups")
    log.info("Backed up %d existing lip sync clips: %s" % (len(packages), folder))
    return folder


def _prepare_cues(exe, pending, partial=False):
    with ThreadPoolExecutor(max_workers=4) as executor, progress.scope(len(pending), "Preparing audio cues"):
        futures = [executor.submit(lip_cues.prepare, exe, job.source, job.language, job.transcript)
                   for job in pending]
        cues = []
        try:
            for index, future in enumerate(futures, 1):
                progress.step(f"Preparing audio {index}/{len(futures)}")
                while wait((future,), timeout=0.1).not_done:
                    progress.checkpoint()
                progress.checkpoint()
                try:
                    cues.append(future.result())
                except (ValueError, RuntimeError, subprocess.TimeoutExpired, KeyError) as exc:
                    if not partial or isinstance(exc, progress.Cancelled):
                        raise
                    job = pending[index - 1]
                    message = f"Skipped: {job.phrase} / {job.language} | {exc}"
                    log.warning(message)
                    if sum(item is None for item in cues) < 10:
                        log.summary(message[:240])
                    cues.append(None)
        except Exception:
            for future in futures:
                future.cancel()
            raise
    skipped = cues.count(None)
    if skipped > 10:
        log.summary(f"{skipped - 10} more skipped recordings. See Output Log.")
    return cues


def build(mod, sid, languages, blueprint_path=None, partial=False):
    progress.step("Checking Wwise events and source audio")
    blueprint, content, rows = editor_build.prepare(mod, sid, languages, blueprint_path, partial)
    progress.step("Selecting donors and checking existing clips")
    if not any(row["phrase"]["speaker"] != PLAYER for row in rows):
        raise RuntimeError("No voiced NPC phrases to build.")
    exe = lip_cues.executable()
    faces, jobs = _plan(mod, sid, content, rows, partial)
    table = editor_build.RuntimeTable(blueprint, content, "FaceAnimation", "voice_localized_assets_container")
    pending = [job for job in jobs if job.needs_build]
    written = 0
    try:
        progress.step("Preparing audio cues")
        cues = _prepare_cues(exe, pending, partial)
        if len(cues) != len(pending):
            raise RuntimeError("Incomplete audio cue results.")
        skipped = {(job.phrase, job.language) for job, cue in zip(pending, cues) if cue is None}
        jobs = [job for job in jobs if (job.phrase, job.language) not in skipped]
        if not jobs:
            raise RuntimeError("No usable NPC recordings to build.")
        pending = [job for job in jobs if job.needs_build]
        cues = [cue for cue in cues if cue is not None]
        updates = sum(job.clip is not None for job in pending)
        slots = {}
        for job in jobs:
            slots.setdefault(job.phrase, {})[job.language] = job.object_path
        payload, expected = _table_update(table, slots)
        progress.step("Backing up and saving animation clips")
        backup = _backup_updated_clips(mod, sid, content, pending)
        with progress.scope(len(pending), "Saving animation clips"):
            for index, (job, (times, weights, method)) in enumerate(zip(pending, cues), 1):
                progress.step(f"Saving clip {index}/{len(pending)} — {job.phrase} ({job.language})")
                face = faces[job.speaker]
                clip = face_animation.build(job.package, job.signature, face, job.source["seconds"],
                                            times, weights, job.clip, laugh=lip_cues.is_laugh(job.transcript),
                                            backup=backup, label=f"{job.phrase} ({job.language})")
                if clip.get_path_name() != job.object_path:
                    raise RuntimeError("Unexpected saved lip sync asset path: " + clip.get_path_name())
                written += 1
                log.info("Lip sync %d/%d | %s | %s | %s" % (index, len(pending), job.phrase, job.language, method))
        progress.step("Saving and verifying FaceAnimation")
    except progress.Cancelled:
        log.summary(f"Clips saved before cancellation: {written}. FaceAnimation table was not written. "
                    "Run Build Lip Sync again to reuse completed clips.")
        raise
    if payload is not None:
        table.save(payload)
        if inspection.face_bindings(table.file) != expected:
            raise RuntimeError("Saved FaceAnimation failed verification: " + table.package)
    action = "saved" if payload is not None else "assignments retained"
    total = sum(len(row) for row in expected.values())
    counts = ", ".join(f"{lang}: {sum(lang in row for row in slots.values())}" for lang in languages)
    log.summary("Processed: %d NPC phrases, %d clips (%s).\n"
                "Created: %d. Updated: %d. Reused: %d.\n"
                "FaceAnimation %s: %d bindings in the table." %
                (len(slots), len(jobs), counts, len(pending) - updates, updates,
                 len(jobs) - len(pending), action, total))
    log.info("FaceAnimation table: " + table.package)
    return 0
