# -*- coding: utf-8 -*-
"""Rebuild the LRC text and write it back into the audio container."""
from . import audio_meta, lrc
from .romaji import Token, to_romaji


def build_new_text(rec, cfg):
    """Return (new_text, diffs)."""
    field, text = audio_meta.read_lyrics(rec["path"])
    if not text:
        return None, []
    doc = lrc.LrcDoc(text)
    by_idx = {e.line_idx: e for e in doc.entries}

    repl = {}
    diffs = []

    for ch in rec.get("changes", []):
        repl[ch["line_idx"]] = ch["new"]
        diffs.append({"line_idx": ch["line_idx"], "ts": ch["ts"], "jp": ch["jp"],
                      "old": ch["old"], "new": ch["new"], "kind": "format"})

    # 多音字行：无论是否人工决策都整行重建，顺带把助词/促音等格式差异一并修正
    decisions = rec.get("decisions", {}) or {}
    per_line = {}
    for c in rec.get("conflicts", []):
        per_line.setdefault(c["line_idx"], []).append(c)

    mode = rec.get("mode", "split")
    for line_idx, cs in per_line.items():
        toks = [Token(t["surface"], t["reading"], t["pos"]) for t in cs[0]["tokens"]]
        for c in cs:
            rd = decisions.get(c.get("group")) or c["file_reading"]
            i = c["token_index"]
            toks[i] = Token(toks[i].surface, rd, toks[i].pos)
        new = to_romaji(toks, long_vowel=mode, cfg=cfg)
        e = by_idx.get(line_idx)
        old = " ".join(e.text.split()) if e else ""
        if new != old:
            repl[line_idx] = new
            diffs.append({"line_idx": line_idx, "ts": e.ts if e else None,
                          "jp": (e.text if e else ""), "old": old, "new": new,
                          "kind": "reading"})

    # 复核页保存的整行手动修改优先于上面按读音重建的结果
    for key, txt in (rec.get("line_overrides") or {}).items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        e = by_idx.get(idx)
        if e is None:
            continue
        old = " ".join(e.text.split())
        new = " ".join(str(txt).split())
        if new and new != old:
            repl[idx] = new
            # 整行修改是最终结果，去掉同一行的中间 diff，避免重复计数
            diffs = [d for d in diffs if d["line_idx"] != idx]
            diffs.append({"line_idx": idx, "ts": e.ts, "jp": e.text,
                          "old": old, "new": new, "kind": "manual"})

    if not repl:
        return text, []
    return doc.render(repl), diffs


def apply_song(rec, cfg, dry_run=False):
    new_text, diffs = build_new_text(rec, cfg)
    if new_text is None:
        return {"status": "no_lyrics", "diffs": []}
    if not diffs:
        return {"status": "unchanged", "diffs": []}
    if dry_run:
        return {"status": "dry_run", "diffs": diffs, "text": new_text}
    audio_meta.write_lyrics(rec["path"], new_text, backup=cfg.backup)
    ok = audio_meta.verify_roundtrip(rec["path"], new_text)
    return {"status": "written" if ok else "verify_failed", "diffs": diffs}
