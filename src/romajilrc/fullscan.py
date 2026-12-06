# -*- coding: utf-8 -*-
"""全曲扫描：按 LRC 时间戳逐句识别音频，生成罗马音并与现有歌词比对。"""
import difflib
import json
import os
import re

from . import audio_meta, lrc
from .analyze import song_id
from .romaji import kana_to_romaji

MODES = ("split", "merge", "strip")


def _norm(s):
    """只保留英文字母，用于忽略空格、促音符号和标点差异。"""
    return re.sub(r"[^a-z]", "", (s or "").lower())


def _fmt_ts(ts):
    m = int(ts // 60)
    s = ts - m * 60
    return "[%02d:%06.3f]" % (m, s)


def _line_pairs(doc):
    """[(ts, 日文, 现有罗马音)]，只取有日文的时间戳。"""
    out = []
    for ts, g in sorted(doc.groups().items()):
        if not g.get("JP"):
            continue
        jp = " ".join(e.text for e in g["JP"])
        ro = " ".join(e.text for e in g["RO"]) if g.get("RO") else ""
        out.append((ts, jp, ro))
    return out


def _compare(kana, lrc_romaji):
    variants = {m: kana_to_romaji(kana, long_vowel=m) for m in MODES}
    if not lrc_romaji.strip():
        return variants["split"], None, "no_lrc", variants
    target = _norm(lrc_romaji)
    best = None
    for mode, text in variants.items():
        sim = difflib.SequenceMatcher(None, _norm(text), target).ratio()
        if best is None or sim > best[0]:
            best = (sim, mode, text)
    sim, mode, text = best
    status = "ok" if sim >= 0.9 else ("check" if sim >= 0.7 else "diff")
    return text, round(sim, 3), status, variants


def scan_song(path, cfg, scorer, workdir, outdir, sid=None):
    field, text = audio_meta.read_lyrics(path)
    if not text:
        # 没有内嵌歌词时，允许用音频同名的独立 .lrc
        sidecar = os.path.splitext(path)[0] + ".lrc"
        if os.path.exists(sidecar):
            with open(sidecar, encoding="utf-8") as fo:
                text = fo.read()
            field = "external .lrc"
    sid = sid or song_id(path)
    base = {
        "id": sid,
        "file": os.path.basename(path),
        "lyric_field": field,
        "acoustic_model": os.path.basename(cfg.model_dir.rstrip("/\\")),
    }
    if not text:
        base["status"] = "no_lyrics"
        return base

    doc = lrc.LrcDoc(text)
    pairs = _line_pairs(doc)
    if not pairs:
        base["status"] = "no_jp_lines"
        return base

    segments = []
    for i, (ts, _, _) in enumerate(pairs):
        start = max(0.0, ts - 0.25)
        end = (pairs[i + 1][0] - 0.1) if i + 1 < len(pairs) else (ts + 8.0)
        end = min(end, start + 12.0)
        segments.append((start, max(start + 0.5, end)))

    kanas = scorer.transcribe_segments(path, segments, workdir)

    lines = []
    for (ts, jp, lrc_ro), kana in zip(pairs, kanas):
        asr_ro, sim, status, variants = _compare(kana, lrc_ro)
        lines.append({
            "ts": ts,
            "jp": jp,
            "lrc_romaji": lrc_ro,
            "asr_kana": kana,
            "asr_romaji": asr_ro,
            "similarity": sim,
            "status": status,
            "variants": variants,
        })

    ok = sum(1 for x in lines if x["status"] == "ok")
    check = sum(1 for x in lines if x["status"] == "check")
    diff = sum(1 for x in lines if x["status"] == "diff")
    sims = [x["similarity"] for x in lines if x["similarity"] is not None]
    rec = dict(base)
    rec.update({
        "status": "ok",
        "lines": lines,
        "summary": {
            "lines": len(lines),
            "ok": ok,
            "check": check,
            "diff": diff,
            "no_lrc": sum(1 for x in lines if x["status"] == "no_lrc"),
            "mean_similarity": round(sum(sims) / len(sims), 3) if sims else None,
        },
    })

    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, sid + ".json"), "w", encoding="utf-8") as fo:
        json.dump(rec, fo, ensure_ascii=False, indent=1)
    with open(os.path.join(outdir, sid + ".lrc"), "w", encoding="utf-8") as fo:
        for x in lines:
            fo.write("%s%s\n" % (_fmt_ts(x["ts"]), x["asr_romaji"]))
    return rec
