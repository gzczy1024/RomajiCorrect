# -*- coding: utf-8 -*-
"""Kana -> romaji conversion (Hepburn, mora-segmented).

Rules:
  R1 sokuon  : 'C + full next syllable (っか -> 'k ka), works across token borders
  R2 hatsuon : always a standalone "n"
  R3 choonpu : ー repeats the previous vowel, merged into that unit
               (long_vowel="strip" drops it instead, for files that omit it)
  R4 length  : vowel sequences merged only inside one token (long_vowel="merge")
  R6 particle: は -> wa, へ -> e, を -> wo
  Literal tokens (Latin words, digits, symbols) pass through untouched.
"""
import csv
import hashlib
import os

PKG_DIR = os.path.dirname(os.path.abspath(__file__))   # RomajiCorrect/src/romajilrc
SRC_DIR = os.path.dirname(PKG_DIR)                     # RomajiCorrect/src
REPO_DIR = os.path.dirname(SRC_DIR)                    # RomajiCorrect

VOWELS = set("aiueo")

MERGE_PAIRS = {
    ("a", "あ"): "a",
    ("i", "い"): "i",
    ("u", "う"): "u",
    ("e", "え"): "e",
    ("e", "い"): "i",
    ("o", "お"): "o",
    ("o", "う"): "u",
}

_SPECIAL = {"っ", "ん", "ー", "ヵ", "ヶ"}

OPEN_BRACKETS = "「『（【〈《"
CLOSE_BRACKETS = "」』）】〉》"
PUNCT = "！？!?。、，,．.…‥・「」『』（）【】〈〉《》〜～-"

PUNCT_MAP = {
    "？": "?", "！": "!", "，": ",", "．": ".", "：": ":",
    "；": ";", "（": "(", "）": ")", "、": ",", "。": ".",
    "・": " ", "〜": "~", "～": "~", "　": " ",
}

NO_MERGE_POS = {"動詞", "形容詞", "助動詞"}

# 读音形（发音）与书写假名不一致的词
KANA_OVERRIDE = {
    "言う": "イウ",
}


def _table_candidates():
    """按优先级列出候选映射表：显式指定 > 环境变量 > 用户表 > 内置默认表。"""
    return [os.environ.get("ROMAJI_TABLE"),
            os.path.join(REPO_DIR, "config", "kana2romaji.csv"),
            os.path.join(REPO_DIR, "config", "kana2romaji.default.csv")]


def _table_path():
    for p in _table_candidates():
        if p and os.path.exists(p):
            return p
    raise FileNotFoundError("kana2romaji.csv not found")


def _load_table(path):
    table = {}
    with open(path, "r", encoding="utf-8-sig") as f:
        for row in csv.reader(f):
            if not row:
                continue
            key = row[0].strip()
            if not key or key.startswith("#") or key.lower() == "kana":
                continue          # 注释行 / 表头
            if len(row) < 2:
                continue
            romaji = row[1].strip()
            if key in _SPECIAL or romaji in ("", "*"):
                continue
            table[key] = romaji
    return table


def reload_table(path=None):
    """(Re)load the kana table; returns info about the table actually used."""
    global TABLE, MAXLEN, TABLE_PATH, TABLE_SHA1
    p = path or _table_path()
    TABLE = _load_table(p)
    MAXLEN = max(len(k) for k in TABLE)
    TABLE_PATH = p
    with open(p, "rb") as f:
        TABLE_SHA1 = hashlib.sha1(f.read()).hexdigest()[:12]
    return table_info()


def table_info():
    return {"path": TABLE_PATH, "sha1": TABLE_SHA1, "entries": len(TABLE)}


def read_table(path):
    """Raw (kana -> romaji) of an arbitrary table file, for diffing."""
    return _load_table(path)


def default_table_path():
    return os.path.join(REPO_DIR, "config", "kana2romaji.default.csv")


TABLE = _load_table(_table_path())
MAXLEN = max(len(k) for k in TABLE)
TABLE_PATH = _table_path()
with open(TABLE_PATH, "rb") as _f:
    TABLE_SHA1 = hashlib.sha1(_f.read()).hexdigest()[:12]


def kata2hira(s):
    out = []
    for ch in s:
        o = ord(ch)
        out.append(chr(o - 0x60) if 0x30A1 <= o <= 0x30F6 else ch)
    return "".join(out)


def is_kana(ch):
    o = ord(ch)
    return 0x3041 <= o <= 0x309F or 0x30A1 <= o <= 0x30FF


def last_vowel(romaji):
    for ch in reversed(romaji):
        if ch in VOWELS:
            return ch
    return ""


def _consonant(romaji):
    i = len(romaji)
    while i > 0 and romaji[i - 1] in VOWELS:
        i -= 1
    return romaji[:i]


def _match(s, i):
    for n in range(min(MAXLEN, len(s) - i), 0, -1):
        piece = s[i:i + n]
        if piece in TABLE:
            return n, TABLE[piece]
    return None


def units_flat(s, long_vowel="split", starts=None, no_merge_at=None,
               yotsugana=False):
    starts = starts or set()
    no_merge_at = no_merge_at or set()
    merge_long = (long_vowel == "merge")
    out = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if yotsugana and ch in "ぢづ" and (i + 1 >= n or s[i + 1] not in "ゃゅょ"):
            out.append("di" if ch == "ぢ" else "du")
            i += 1
            continue
        if ch == "っ":
            m = _match(s, i + 1)
            if m is None:
                out.append("'")
                i += 1
                continue
            cons = _consonant(m[1])
            out.append("'" + cons if cons else "'")
            i += 1
            continue
        if ch == "ん":
            out.append("n")
            i += 1
            continue
        if ch == "ー":
            if long_vowel != "strip" and out:
                v = last_vowel(out[-1])
                if v:
                    out[-1] = out[-1] + v
            i += 1
            continue
        if ch in "ぁぃぅぇぉ":
            # 小書き母音（ねぇ・すごぃ）: 前の音に吸収される
            i += 1
            continue
        m = _match(s, i)
        if m is None:
            out.append(PUNCT_MAP.get(ch, ch))
            i += 1
            continue
        klen, romaji = m
        nxt_i = i + klen
        if (merge_long and nxt_i < n and nxt_i not in starts
                and nxt_i not in no_merge_at):
            add = MERGE_PAIRS.get((last_vowel(romaji), s[nxt_i]))
            if add is not None:
                out.append(romaji + add)
                i = nxt_i + 1
                continue
        out.append(romaji)
        i = klen + i
    return out


class Token(object):
    __slots__ = ("surface", "reading", "pos")

    def __init__(self, surface, reading, pos=""):
        self.surface = surface
        self.reading = reading
        self.pos = pos

    def __repr__(self):
        return "Token(%r,%r,%r)" % (self.surface, self.reading, self.pos)


def _token_kana(tok, cfg=None):
    if tok.surface in KANA_OVERRIDE:
        return kata2hira(KANA_OVERRIDE[tok.surface])
    if cfg is not None:
        if tok.surface == "は" and tok.pos == "助詞" and cfg.particle_ha != "ha":
            return "わ"
        if tok.surface == "へ" and tok.pos == "助詞" and cfg.particle_he != "he":
            return "え"
    else:
        if tok.surface == "は" and tok.pos == "助詞":
            return "わ"
        if tok.surface == "へ" and tok.pos == "助詞":
            return "え"
    return kata2hira(tok.reading)


def _flatten(tokens, cfg=None):
    kana, starts, no_merge = "", set(), set()
    for t in tokens:
        k = _token_kana(t, cfg)
        if not k:
            continue
        if kana:
            starts.add(len(kana))
        if t.pos in NO_MERGE_POS and k[-1] in ("う", "い"):
            no_merge.add(len(kana) + len(k) - 1)
        kana += k
    return kana, starts, no_merge


def to_units(tokens, long_vowel="split", cfg=None, sokuon="quote",
             yotsugana=False):
    out, buf = [], []

    def flush():
        if buf:
            kana, starts, no_merge = _flatten(buf, cfg)
            out.extend(units_flat(kana, long_vowel=long_vowel, starts=starts,
                                  no_merge_at=no_merge, yotsugana=yotsugana))
            del buf[:]

    for t in tokens:
        if t.pos == "LITERAL" or (t.pos == "UNKNOWN" and t.reading == t.surface):
            flush()
            lit = t.surface
            if lit.strip():
                out.append(lit)
            continue
        buf.append(t)
    flush()
    return render_sokuon(out, sokuon)


def render_sokuon(units, style="quote"):
    """Render gemination markers.

    quote  : 'k ka        (default)
    short  : 'k ka -> 'k ka but 'sh -> 's, 'ts -> 't
    double : 'k + ka -> kka        (classic joined spelling)
    drop   : remove the marker entirely
    """
    if style == "quote":
        return units
    out, i = [], 0
    while i < len(units):
        u = units[i]
        if u.startswith("'"):
            cons = u[1:]
            if style == "drop":
                i += 1
                continue
            if style == "short":
                out.append("'" + (cons[0] if cons else ""))
                i += 1
                continue
            nxt = units[i + 1] if i + 1 < len(units) else ""
            if nxt:
                letter = "t" if cons == "ch" else (cons[0] if cons else "")
                out.append(letter + nxt)
                i += 2
                continue
            out.append(cons[:1])
            i += 1
            continue
        out.append(u)
        i += 1
    return out


def join_units(units):
    res = ""
    for u in units:
        if not u:
            continue
        if u in OPEN_BRACKETS:
            res += u
        elif u in CLOSE_BRACKETS or (len(u) == 1 and u in PUNCT):
            res += (" " if res else "") + u
        elif res and (res[-1] in OPEN_BRACKETS or res[-1] in CLOSE_BRACKETS):
            res += u
        else:
            res += (" " if res else "") + u
    return res


def to_romaji(tokens, long_vowel="split", cfg=None, sokuon="quote",
              yotsugana=False):
    return join_units(to_units(tokens, long_vowel=long_vowel, cfg=cfg,
                               sokuon=sokuon, yotsugana=yotsugana))


def to_kana(tokens, cfg=None):
    parts = []
    for t in tokens:
        if t.pos == "LITERAL":
            continue
        parts.append(_token_kana(t, cfg))
    return "".join(parts)


def kana_to_romaji(s, long_vowel="split"):
    """把一段假名（通常是声学模型的识别结果）转成罗马音。"""
    return join_units(units_flat(kata2hira(s), long_vowel=long_vowel))


def strip_sep(s):
    return s.replace(" ", "").replace("'", "")
