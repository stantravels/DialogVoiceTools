"""Build and assign localized face animations for the dialog's NPC."""
import hashlib
import json
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

import unreal

from . import dialog, editor_build, face_animation, inspection, lip_cues, log, paths, progress, texttool, wwise_read
from .dialog import PLAYER


@dataclass(frozen=True)
class Job:
    phrase: str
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


def _speaker(phrases):
    speakers = sorted({phrase["speaker"] for phrase in phrases} - {PLAYER})
    if len(speakers) != 1:
        raise RuntimeError("Lip Sync requires one NPC speaker, found: " + ", ".join(speakers))
    return speakers[0]


def check_donors(mod, sid):
    progress.step("Checking and sampling facial donors")
    info = dialog.load_dialog(mod, sid)
    speaker = _speaker(info["phrases"])
    face_animation.palette(speaker, mod, info["sid"])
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
    wwise_names = {locale: language for language, locale in language_names.items()}
    original = {sid: {wwise_names[locale]: path for locale, path in row.items()} for sid, row in saved.items()}
    payload = _entries(_entries({}, original), slots)
    merged = {sid: saved.get(sid, {}) | expected.get(sid, {}) for sid in saved.keys() | expected.keys()}
    return payload, merged


def _plan(mod, sid, content, rows, speaker):
    languages_names = wwise_read.WWISE_TO_TABLE_LANGUAGE
    texts = {key: value for asset in texttool.find_topic_assets(content)
             for key, value in texttool.phrase_texts(asset).items()}
    if not texts:
        raise RuntimeError("No saved TextTool strings found")
    face = face_animation.palette(speaker, mod, sid)
    base = "/%s/Animations/Face/DVT/%s" % (mod, sid)
    dirty = {p.get_path_name() for p in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    jobs = []
    for row in rows:
        phrase = row["phrase"]
        if phrase["speaker"] != speaker:
            continue
        for language, source in row["sources"].items():
            progress.checkpoint()
            _enum(language)
            transcript = texts.get(phrase["text_sid"], {}).get(languages_names[language], "")
            if not transcript.strip():
                raise RuntimeError("No saved TextTool text for %s / %s" % (phrase["sid"], language))
            tag = languages_names[language][:2].upper()
            name = "AS_FAC_%s_%s" % (tag, phrase["sid"])
            package = base + "/" + name
            data = hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest()
            version = "dvt-face-v2-laugh-sustained" if lip_cues.is_laugh(transcript) else "dvt-face-v2"
            signature = hashlib.sha256(json.dumps(
                [version, data, transcript, language, face[-1]], ensure_ascii=False
            ).encode("utf-8")).hexdigest()
            clip, needs_build = face_animation.existing_clip(package, signature, face, source["seconds"], dirty)
            jobs.append(Job(phrase["sid"], language, source, transcript, package, signature, clip, needs_build))
    return face, jobs


def _backup_updated_clips(mod, sid, content, pending):
    packages = [job.package for job in pending if job.clip is not None]
    if not packages:
        return
    base = paths.output_dir(mod, sid) / "lip-sync-backups"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="clips-", dir=base))
    for package in packages:
        progress.checkpoint()
        local = content / package.removeprefix("/" + mod + "/")
        for suffix in (".uasset", ".uexp", ".ubulk"):
            source = local.with_suffix(suffix)
            if suffix == ".uasset" or source.is_file():
                shutil.copy2(source, folder / source.name)
    log.info("Backed up %d existing lip sync clips: %s" % (len(packages), folder))


def _prepare_cues(exe, pending):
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
                cues.append(future.result())
        except Exception:
            for future in futures:
                future.cancel()
            raise
    return cues


def build(mod, sid, languages, blueprint_path=None):
    progress.step("Checking Wwise events and source audio")
    blueprint, content, rows = editor_build.prepare(mod, sid, languages, blueprint_path)
    progress.step("Selecting donors and checking existing clips")
    speaker = _speaker(row["phrase"] for row in rows)
    exe = lip_cues.executable()
    face, jobs = _plan(mod, sid, content, rows, speaker)
    table = editor_build.RuntimeTable(blueprint, content, "FaceAnimation", "voice_localized_assets_container")
    slots = {}
    for job in jobs:
        slots.setdefault(job.phrase, {})[job.language] = job.object_path
    payload, expected = _table_update(table, slots)
    pending = [job for job in jobs if job.needs_build]
    updates = sum(job.clip is not None for job in pending)
    log.info("Preparing lip sync for %s: %d new, %d to update, %d reusable."
             % (speaker, len(pending) - updates, updates, len(jobs) - len(pending)))
    written = 0
    try:
        progress.step("Preparing audio cues")
        cues = _prepare_cues(exe, pending)
        progress.step("Backing up and saving animation clips")
        _backup_updated_clips(mod, sid, content, pending)
        with progress.scope(len(pending), "Saving animation clips"):
            for index, (job, (times, weights, method)) in enumerate(zip(pending, cues), 1):
                progress.step(f"Saving clip {index}/{len(pending)} — {job.phrase} ({job.language})")
                clip = face_animation.build(job.package, job.signature, face, job.source["seconds"], times, weights, job.clip)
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
    log.summary("FaceAnimation %s: %d NPC phrases, %d localized clips.\n"
                "Created: %d. Updated: %d. Reused: %d.\nLanguages: %s." %
                (action, len(slots), len(jobs), len(pending) - updates, updates,
                 len(jobs) - len(pending), ", ".join(languages)))
    log.info("FaceAnimation table: " + table.package)
    return 0
