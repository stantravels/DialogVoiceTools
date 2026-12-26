"""Read-only Zone Kit dialog diagnostics."""
import struct
from collections import defaultdict

from . import audio, dialog, log, paths, texttool, wwise_read


def bindings(asset):
    """Read the tagged Assets map and indexed soft paths used by ST_MainDialog."""
    data = asset.read_bytes()
    strings = texttool.read_fstrings(data)
    names = texttool.name_table(strings)
    error = ValueError("unsupported Voiceover layout: " + str(asset))
    if not {"DialogRuntimeData", "NameToAsset_AssetContainer", "Voiceover"} <= set(names):
        raise error

    # The summary stores name count/offset followed by soft path count/offset.
    name_offset = next(pos for pos, name in strings if name == names[0])
    summary = data.find(struct.pack("<II", len(names), name_offset), 0, name_offset)
    if summary < 0:
        raise error
    count, offset = struct.unpack_from("<II", data, summary + 8)
    # Unreal omits a default empty Assets map and its property types.
    if not count and "Assets" not in names:
        return {}
    if not {"Assets", "MapProperty", "SoftObjectPath", "NameProperty"} <= set(names):
        raise error
    events = []
    for i in range(count):
        package, pn, obj, on, sub = struct.unpack_from("<5I", data, offset + i * 20)
        if pn or on or sub or max(package, obj) >= len(names):
            raise error
        if names[package].split("/")[-1] != names[obj]:
            raise error
        events.append(names[obj])

    tag = struct.pack("<7I", names.index("Assets"), 0, names.index("MapProperty"),
                      0, 2, names.index("NameProperty"), 0)
    start = data.find(tag, offset + count * 20)
    if start < 0:
        if not count:
            return {}
        raise error
    size, flags, removed, rows = struct.unpack_from("<IBII", data, start + 68)
    if flags != 8 or removed or size != 8 + 12 * rows:
        raise error
    result = {}
    for i in range(rows):
        key, number, index = struct.unpack_from("<3I", data, start + 81 + i * 12)
        if key >= len(names) or index >= len(events):
            raise error
        sid = names[key] + ("_%d" % (number - 1) if number else "")
        if sid in result:
            raise error
        result[sid] = events[index]
    return result


def face_bindings(asset):
    """Read the default-voice language map saved by DVT's FaceAnimation builder."""
    data = asset.read_bytes()
    strings = texttool.read_fstrings(data)
    names = texttool.name_table(strings)
    error = ValueError("Unsupported FaceAnimation layout: " + str(asset))

    def index(name):
        try:
            return names.index(name)
        except ValueError:
            raise error from None

    name_offset = next((pos for pos, name in strings if names and name == names[0]), 0)
    summary = data.find(struct.pack("<II", len(names), name_offset), 0, name_offset)
    if summary < 0:
        raise error
    count, offset = struct.unpack_from("<II", data, summary + 8)
    references = []
    for package, pn, obj, on, sub in struct.iter_unpack("<5I", data[offset:offset + count * 20]):
        if pn or on or sub or max(package, obj) >= len(names) or names[package].split("/")[-1] != names[obj]:
            raise error
        references.append(names[package] + "." + names[obj])

    if not count and "VoiceLocalizedAssetsContainer" not in names:
        return {}
    tag = struct.pack("<9I", index("VoiceLocalizedAssetsContainer"), 0, index("MapProperty"), 0, 2,
                      index("NameProperty"), 0, 0, index("StructProperty"))
    start = data.find(tag, offset + count * 20)
    if start < 0:
        if not count:
            return {}
        raise error
    size, flags, removed, rows = struct.unpack_from("<IBII", data, start + 68)
    if flags or removed:
        raise error
    offset = start + 81
    result = {}
    for _ in range(rows):
        key, number = struct.unpack_from("<2I", data, offset)
        if key >= len(names):
            raise error
        sid = names[key] + ("_%d" % (number - 1) if number else "")
        map_size, variant_flags, variant_removed, variants, voice, voice_number = struct.unpack_from(
            "<IB4I", data, offset + 76)
        if variant_flags or variant_removed or variants != 1 or voice != index("None") or voice_number:
            raise error
        language_count = struct.unpack_from("<I", data, offset + 210)[0]
        if sid in result or map_size != 141 + 12 * language_count:
            raise error
        languages = {}
        for i in range(language_count):
            language, number, ref = struct.unpack_from("<3I", data, offset + 214 + i * 12)
            if language >= len(names) or number or ref >= len(references):
                raise error
            prefix, sep, locale = names[language].partition("::")
            if prefix != "ELocalizationLanguage" or not sep or locale in languages:
                raise error
            languages[locale] = references[ref]
        result[sid] = languages
        offset += 89 + map_size
    if offset != start + 73 + size:
        raise error
    return result


def describe_audio(matches, language):
    if not matches:
        return "no matching Wwise voice event"
    if len(matches) > 1:
        return "ambiguous Wwise event"
    event = matches[0]
    for issue in event["problems"]:
        if issue.startswith("event has"):
            return issue
    path = event["files"].get(language)
    if not path:
        return "no WAV for " + language
    try:
        return "%s | %.3f s" % (path, audio.duration(path))
    except FileNotFoundError:
        return "missing WAV: " + path
    except (ValueError, OSError, struct.error, ZeroDivisionError) as exc:
        return "cannot read WAV %s: %s" % (path, exc)


def run(mod, sid, language="English(US)"):
    info = dialog.load_dialog(mod, sid)
    content = paths.mod_dir(mod) / "Content"
    texts = {}
    for topic in texttool.find_topic_assets(content):
        texts.update(texttool.phrase_texts(topic))
    tables = list(content.rglob(info["sid"] + "_Voiceover.uasset"))
    mapping = {}
    reason = "no Voiceover binding"
    if len(tables) == 1:
        try:
            mapping = bindings(tables[0])
        except (ValueError, struct.error) as exc:
            reason = str(exc)
    else:
        reason = "expected one Voiceover table, found %d" % len(tables)
    project = paths.wwise_project(mod)
    events = defaultdict(list)
    if project and mapping:
        for event in wwise_read.voice_events(project, set(mapping.values())):
            events[event["name"]].append(event)
    locale = language.split("(")[0]
    log.info("%s / %s | %d phrases | %s" % (mod, sid, len(info["phrases"]), language))
    for phrase in info["phrases"]:
        key = phrase["sid"]
        text = texts.get(phrase["text_sid"], {}).get(locale) or "[missing text: %s]" % phrase["text_sid"]
        name = mapping.get(key)
        detail = reason
        if name:
            detail = describe_audio(events[name], language) if project else "no Wwise project"
        log.info(" | ".join([key, phrase["speaker"], text, name or "-", detail]))
    return 0
