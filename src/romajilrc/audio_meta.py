# -*- coding: utf-8 -*-
"""Read and write lyric tags in audio containers (flac / mp3 / m4a / ogg)."""
import os
import shutil

LYRIC_KEYS = ("LYRICS", "UNSYNCEDLYRICS", "UNSYNCED LYRICS", "LYRIC",
              "LYRICS-JPN", "LYRICS-JP", "LYRICS-ZH", "LYRICS-ENG")

# 同一时间戳可能出现多个歌词字段，日文优先
PREF_SCORE = {"LYRICS": 3, "UNSYNCEDLYRICS": 2, "LYRICS-JPN": 4, "LYRICS-JP": 4,
              "LYRIC": 1, "UNSYNCED LYRICS": 1, "LYRICS-ZH": 1, "LYRICS-ENG": 1}


def _mutagen_open(path):
    from mutagen import File
    return File(path)


def read_lyric_fields(path):
    """Return [(key, text)] of lyric-ish tags, best candidate first."""
    f = _mutagen_open(path)
    if f is None or f.tags is None:
        return []
    found = []

    # ID3 USLT frames
    if hasattr(f.tags, "getall"):
        for frame in f.tags.getall("USLT"):
            txt = getattr(frame, "text", None)
            if txt:
                found.append(("USLT:" + (getattr(frame, "desc", "") or ""), str(txt)))

    for key in f.tags.keys():
        k = str(key).upper()
        if k in LYRIC_KEYS or k in ("©LYR", "USLT"):
            v = f.tags[key]
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            if v:
                found.append((str(key), str(v)))

    def score(item):
        k = item[0].upper()
        return PREF_SCORE.get(k, 0)

    found.sort(key=score, reverse=True)
    return found


def read_lyrics(path):
    fields = read_lyric_fields(path)
    if not fields:
        return None, None
    return fields[0]


def write_lyrics(path, text, backup=True):
    """Write text back into the same tag field it came from; keep everything else."""
    f = _mutagen_open(path)
    if f is None:
        raise RuntimeError("unsupported container: %s" % path)

    key, _ = read_lyrics(path)
    if backup:
        bak = path + ".bak"
        if not os.path.exists(bak):
            shutil.copy2(path, bak)

    ext = os.path.splitext(path)[1].lower()
    if ext == ".mp3" or (hasattr(f.tags, "getall") and key and key.startswith("USLT")):
        from mutagen.id3 import USLT
        if f.tags is None:
            f.add_tags()
        f.tags.delall("USLT")
        f.tags.add(USLT(encoding=3, lang="jpn", desc="", text=text))
    elif ext in (".m4a", ".mp4", ".m4b"):
        f.tags["\xa9lyr"] = [text]
    else:
        # flac / ogg: vorbis comment
        target = key if key and key.upper() not in ("USLT",) else "LYRICS"
        f.tags[target] = text
    f.save()
    return True


def verify_roundtrip(path, expected):
    key, got = read_lyrics(path)
    return got is not None and got.strip() == expected.strip()
