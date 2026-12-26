"""Phrase texts from a TextTool topic asset (DialogModTextToolAsset .uasset), read as bytes.

Zone Kit's Python does not expose the topic's properties (probe 2026-12-12), so strings are read
from the saved package. The localized strings follow their SID marker. Language keys are read
from the package name table. Read-only.
"""
import struct
from pathlib import Path

CLASS_MARKER = b"DialogModTextToolAsset"
TEXT_TRANSLATION = str.maketrans({
    "\u00a0": " ", "\u202f": " ", "\u2007": " ",
    "\u00ad": None, "\u200b": None, "\u200c": None, "\u200d": None,
    "\u2060": None, "\ufeff": None, "\u200e": None, "\u200f": None,
})


def read_fstrings(data):
    """All FStrings in a package: (offset, text). ANSI (len > 0) and UTF-16 (len < 0)."""
    out = []
    i, end = 0, len(data) - 4
    while i < end:
        n = struct.unpack_from("<i", data, i)[0]
        if 1 < n < 20000 and i + 4 + n <= len(data) and data[i + 3 + n] == 0:
            raw = data[i + 4:i + 3 + n]
            if all(32 <= c < 127 or c in (9, 10, 13) for c in raw):
                out.append((i, raw.decode("ascii")))
                i += 4 + n
                continue
        if -20000 < n < -1 and i + 4 - 2 * n <= len(data):
            raw = data[i + 4:i + 2 - 2 * n]
            if data[i + 2 - 2 * n:i + 4 - 2 * n] == b"\0\0":
                try:
                    text = raw.decode("utf-16-le")
                except UnicodeDecodeError:
                    text = None
                if text:
                    text = text.translate(TEXT_TRANSLATION)
                if text and all(ch.isprintable() or ch in "\r\n\t" for ch in text):
                    out.append((i, text))
                    i += 4 - 2 * n
                    continue
        i += 1
    return out


def name_table(strings):
    """The package name table: the longest run of ANSI FStrings each followed by a 4-byte hash."""
    best, run = [], []
    for (off, text), (off2, text2) in zip(strings, strings[1:]):
        if not run:
            run = [(off, text)]
        if off2 == off + 4 + len(text.encode("utf-8")) + 1 + 4:
            run.append((off2, text2))
        else:
            if len(run) > len(best):
                best = run
            run = []
    return [text for _, text in best]


def phrase_texts(path):
    """{phrase_sid: {language: text}} from one topic asset.

    Each text is a value of the LanguagesToLocalizedStrings map; its key (an FName of
    ELocalizationLanguage::<Lang>) is serialized right before it as (name index, number).
    """
    data = Path(path).read_bytes()
    strings = read_fstrings(data)
    names = name_table(strings)
    languages = {i: n.split("::", 1)[1] for i, n in enumerate(names) if n.startswith("ELocalizationLanguage::")}
    result = {}
    phrase = None
    for off, text in strings:
        if text.startswith("sid_phrase_"):
            phrase = {}
            result[text[len("sid_phrase_"):]] = phrase
            continue
        if text.startswith(("sid_label_", "sid_topic_")):
            phrase = None
            continue
        if phrase is not None and off >= 8:
            index, number = struct.unpack_from("<ii", data, off - 8)
            if number == 0 and index in languages:
                phrase[languages[index]] = text
    return result


def find_topic_assets(content_dir, topic_sid=None):
    """Topic .uasset files under a mod's Content (optionally containing topic_sid)."""
    found = []
    for path in Path(content_dir).rglob("*.uasset"):
        try:
            if path.stat().st_size > 8_000_000:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if CLASS_MARKER in data and (topic_sid is None or topic_sid.encode("ascii") in data):
            found.append(path)
    return found
