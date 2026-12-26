"""Read-only view of a mod's Wwise project: voice events -> sound -> source WAV per language.

Event (Events/**.wwu) -> Action Target -> Sound (Actor-Mixer Hierarchy/**.wwu)
-> AudioFileSource per Language -> <Originals>/Voices/<Language>/<AudioFile>.
Originals comes from the .wproj (MiscSettingEntry "Originals"). Nothing is written.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

from . import progress

WWISE_TO_TABLE_LANGUAGE = {"English(US)": "English", "Ukrainian(UA)": "Ukrainian"}


def originals_dir(wproj):
    root = ET.parse(wproj).getroot()
    for entry in root.iter("MiscSettingEntry"):
        if entry.get("Name") == "Originals" and (entry.text or "").strip():
            return (Path(wproj).parent / entry.text.strip().replace("\\", "/")).resolve()
    return (Path(wproj).parent / "Originals").resolve()


def _contains_any(path, needles):
    if not needles:
        return True
    data = path.read_bytes()
    return any(n in data for n in needles)


# Keep compact records, never the full XML trees or the results of WAV checks.
_work_units = {}


def _records(project, folder, parser, needles, strict):
    directory = project / folder
    cache = _work_units.setdefault(directory, {})
    files = sorted(directory.rglob("*.wwu"))
    for removed in cache.keys() - set(files):
        del cache[removed]
    for index, path in enumerate(files):
        if index % 16 == 0:
            progress.checkpoint()
        if not strict and not _contains_any(path, needles):
            continue
        stat = path.stat()
        stamp = stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns
        cached = cache.get(path)
        if cached is None or cached[0] != stamp:
            try:
                records = parser(ET.parse(path).getroot(), project, path)
            except ET.ParseError:
                if strict:
                    raise
                continue
            cache[path] = stamp, records
        yield cache[path][1]


def _sound_records(root, project, wwu):
    sounds = {}
    parents = {child: parent for parent in root.iter() for child in parent}
    for node in root.iter("Sound"):
        parent = parents.get(node)
        while parent is not None and parent.tag not in ("ActorMixer", "WorkUnit"):
            parent = parents.get(parent)
        sources = [{"language": src.findtext("Language"), "file": src.findtext("AudioFile")}
                   for src in node.iter("AudioFileSource")]
        sounds[node.get("ID")] = {"name": node.get("Name"), "workunit": str(wwu.relative_to(project)),
                                  "mixer": parent.get("Name") if parent is not None and parent.tag == "ActorMixer" else None,
                                  "sources": sources}
    return sounds


def _sounds(project, wanted_ids=None, *, strict=False):
    needles = [i.encode("ascii") for i in wanted_ids] if wanted_ids else None
    sounds = {}
    for records in _records(project, "Actor-Mixer Hierarchy", _sound_records, needles, strict):
        sounds.update(records)
    return sounds


def _event_folder(parents, node, project, wwu):
    """Wwise path of an event below Events/, such as Voiceover/SidorJokes/SidorJokes/sidor."""
    names = []
    parent = parents.get(node)
    while parent is not None:
        if parent.tag in ("Folder", "WorkUnit") and parent.get("Name"):
            names.append(parent.get("Name"))
        parent = parents.get(parent)
    names.reverse()
    folder = list(Path(wwu).relative_to(project / "Events").parent.parts)
    # WorkUnit name repeats the file name; keep it once
    return "/".join(folder + [n for n in names if n not in folder])


def _event_records(root, project, wwu):
    found = []
    parents = {child: parent for parent in root.iter() for child in parent}
    for ev in root.iter("Event"):
        name = ev.get("Name")
        targets = []
        for action in ev.iter("Action"):
            for ref in action.iter("Reference"):
                obj = ref.find("ObjectRef")
                if ref.get("Name") == "Target" and obj is not None:
                    targets.append(obj.get("ID", ""))
        found.append((name, _event_folder(parents, ev, project, wwu), targets))
    return found


def voice_events(wwproj, names=None, *, strict=False):
    """[{name, wwise_path, sound, mixer, files: {Language: path}, problems: []}] for events whose
    target is a Sound with language sources (voice). names limits to these event names (fast path:
    a mod's Wwise project is a copy of the vanilla one with ~19k voice events).
    Strict mode parses all work units and retains matching events with invalid targets.
    """
    wproj = wwproj
    project = Path(wproj).parent
    originals = originals_dir(wproj)
    needles = [('Name="%s"' % n).encode("utf-8") for n in names] if names else None
    found = []
    for records in _records(project, "Events", _event_records, needles, strict):
        found.extend(record for record in records if names is None or record[0] in names)
    if not found:
        return []
    sounds = _sounds(project, {t for _, _, ts in found for t in ts} if names else None, strict=strict)
    events = []
    for name, folder, targets in found:
        voice = [sounds[t] for t in targets if t in sounds and any(
            src["language"] not in (None, "SFX") for src in sounds[t]["sources"]
        )]
        if not voice and not strict:
            continue
        sound = voice[0] if voice else {"name": None, "mixer": None, "sources": []}
        files, problems, duplicate_languages = {}, [], set()
        if len(targets) != 1:
            problems.append("event has %d targets" % len(targets))
        if not voice:
            problems.append("event has no direct target Sound with localized sources")
        for src in sound["sources"]:
            lang, file = src["language"], src["file"]
            if lang and file:
                if lang in files:
                    duplicate_languages.add(lang)
                files[lang] = str(originals / "Voices" / lang / file)
        if not strict:
            for lang, path in files.items():
                if not Path(path).is_file():
                    problems.append("missing %s WAV: %s" % (lang, path))
        events.append({"name": name, "wwise_path": folder + "/" + name, "sound": sound["name"],
                       "mixer": sound["mixer"], "files": files, "problems": problems,
                       "duplicate_languages": duplicate_languages})
    return events


def ue_event_assets(mod_content_dir):
    """{event_name: [/<Mod>/... paths]} for packages in the imported Wwise Events directory."""
    mod = Path(mod_content_dir).parent.name
    base = Path(mod_content_dir) / "_STALKER2" / "Audio" / "WwiseAudio" / "Events"
    result = {}
    for path in sorted(base.rglob("*.uasset")):
        rel = path.relative_to(Path(mod_content_dir)).with_suffix("")
        result.setdefault(path.stem, []).append("/%s/%s" % (mod, rel.as_posix()))
    return result
