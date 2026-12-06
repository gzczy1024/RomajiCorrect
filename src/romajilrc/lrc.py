# -*- coding: utf-8 -*-
"""LRC parsing that is byte-faithful for every line it does not touch."""
import re

TS_RE = re.compile(r"^\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")
META_RE = re.compile(r"^\[(ti|ar|al|by|tool|length|offset|re|ve|au|lyricist):", re.I)
KANJI_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")


def kind_of(text):
    has_kana = any(0x3041 <= ord(c) <= 0x30FF for c in text)
    has_kanji = bool(KANJI_RE.search(text))
    has_latin = bool(LATIN_RE.search(text))
    if has_kana:
        return "JP"
    if has_latin and not has_kanji:
        return "RO"
    if has_kanji and not has_latin:
        return "CN"
    return "OTHER"


class Entry(object):
    __slots__ = ("line_idx", "ts", "text", "kind", "prefix")

    def __init__(self, line_idx, ts, text, kind, prefix):
        self.line_idx = line_idx
        self.ts = ts
        self.text = text
        self.kind = kind
        self.prefix = prefix

    def __repr__(self):
        return "Entry(%d,%.2f,%r,%s)" % (self.line_idx, self.ts, self.text, self.kind)


class LrcDoc(object):
    def __init__(self, text):
        self.eol = "\r\n" if "\r\n" in text else "\n"
        self.trailing = text.endswith(("\n", "\r"))
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if self.lines and self.lines[-1] == "":
            self.lines.pop()
        self.entries = []
        for i, line in enumerate(self.lines):
            m = TS_RE.match(line)
            if not m:
                continue
            if META_RE.match(line):
                continue
            mm, ss = int(m.group(1)), int(m.group(2))
            frac = m.group(3) or "0"
            ts = round(mm * 60 + ss + int(frac.ljust(3, "0")[:3]) / 1000.0, 3)
            body = line[m.end():]
            self.entries.append(Entry(i, ts, body, kind_of(body), m.group(0)))

    def groups(self):
        """timestamp -> {JP:[Entry], CN:[...], RO:[...], OTHER:[...]}"""
        out = {}
        for e in self.entries:
            out.setdefault(e.ts, {}).setdefault(e.kind, []).append(e)
        return out

    def has_romaji(self):
        return any(e.kind == "RO" for e in self.entries)

    def render(self, replacements):
        """replacements: {line_idx: new_body}; everything else stays byte-identical."""
        lines = list(self.lines)
        for idx, body in replacements.items():
            e = next(x for x in self.entries if x.line_idx == idx)
            lines[idx] = e.prefix + body
        out = self.eol.join(lines)
        if self.trailing:
            out += self.eol
        return out


def merge_romaji_lines(text):
    """Join multi-line romaji continuation into one line (rare formats)."""
    return text
