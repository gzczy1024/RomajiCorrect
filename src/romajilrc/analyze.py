# -*- coding: utf-8 -*-
"""Per-song analysis: parse lyrics, rebuild romaji, locate reading conflicts."""
import hashlib
import json
import os
import re

from . import audio_meta, lrc, polyphones
from .romaji import Token, to_romaji, strip_sep, kata2hira

ASCII_RUN = re.compile(r"([A-Za-z][A-Za-z._'&\-]*|\s+)")
KANJI_RE = re.compile(r"[\u4e00-\u9fff]")
DIGITS_RE = re.compile(r"[0-9]+")


def song_id(path, root=None):
    """Stable id; uses the path relative to root so same-named files in
    different subfolders do not collide."""
    base = os.path.basename(path)
    key = os.path.relpath(path, root) if root else base
    stem = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff]+", "-",
                  os.path.splitext(base)[0]).strip("-")[:40]
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10] + "_" + stem


def make_tokenizer():
    from sudachipy import dictionary
    d = dictionary.Dictionary()
    try:
        return d.tokenizer()
    except AttributeError:
        return d.create()


def tokenize_line(tok, text):
    """Tokenize, keeping ASCII words/digits and whitespace as literal tokens."""
    out = []
    for part in ASCII_RUN.split(text):
        if not part:
            continue
        if part.isspace():
            out.append(Token(part, part, "LITERAL"))
            continue
        if ASCII_RUN.fullmatch(part):
            out.append(Token(part, part, "LITERAL"))
            continue
        for m in tok.tokenize(part, "C"):
            pos = m.part_of_speech()[0]
            surf = m.surface()
            rd = m.reading_form() or surf
            if rd == surf and KANJI_RE.search(surf):
                out.append(Token(surf, surf, "UNKNOWN"))
            else:
                out.append(Token(surf, rd, pos))
    return out


def gen(tokens, mode, cfg, particles=True, wo_o=False, digits_literal=False,
        sokuon="quote", yotsugana=False):
    """Romanise tokens.

    particles=False renders は/へ as written; wo_o renders を as "o";
    digits_literal keeps Arabic numerals; sokuon selects the っ style;
    yotsugana renders ぢ/づ as di/du.
    """
    if digits_literal:
        tokens = [Token(t.surface, t.surface, "LITERAL")
                  if DIGITS_RE.fullmatch(t.surface) else t
                  for t in tokens]
    if particles and not wo_o:
        return to_romaji(tokens, long_vowel=mode, cfg=cfg, sokuon=sokuon,
                         yotsugana=yotsugana)
    swapped = []
    for t in tokens:
        if not particles and t.pos == "助詞" and t.surface in ("は", "へ"):
            swapped.append(Token(t.surface, "ハ" if t.surface == "は" else "ヘ", t.pos))
        elif wo_o and t.pos == "助詞" and t.surface == "を":
            swapped.append(Token(t.surface, "オ", t.pos))
        else:
            swapped.append(t)
    if particles and wo_o:
        return to_romaji(swapped, long_vowel=mode, cfg=cfg, sokuon=sokuon,
                         yotsugana=yotsugana)

    class _Cfg:
        particle_ha = "ha"
        particle_he = "he"

    return to_romaji(swapped, long_vowel=mode, cfg=_Cfg(), sokuon=sokuon,
                     yotsugana=yotsugana)


MODES = ("split", "merge", "strip")

# 同一行可能同时存在多种书写习惯，逐种组合比对
VARIANTS = [dict(particles=p, wo_o=w, digits_literal=d, sokuon=s, yotsugana=y)
            for p in (False, True)
            for w in (False, True)
            for d in (False, True)
            for y in (False, True)
            for s in ("quote", "short", "double", "drop")]


def reason_of(kw):
    tags = []
    if not kw.get("particles", True):
        tags.append("助词写在假名")
    if kw.get("wo_o"):
        tags.append("を 记作 o")
    if kw.get("digits_literal"):
        tags.append("数字保留")
    if kw.get("yotsugana"):
        tags.append("ぢづ 作 di/du")
    if kw.get("sokuon", "quote") != "quote":
        tags.append("促音写法:%s" % kw["sokuon"])
    return "+".join(tags) or "标点/空格"


def match_variant(toks, orig, mode, cfg):
    """Return the first variant (and whether spacing-only) reproducing orig."""
    for kw in VARIANTS:
        cand = gen(toks, mode, cfg, **kw)
        if cand == orig:
            return kw, False
        if strip_sep(cand) == strip_sep(orig):
            return kw, True
    return None, None


def detect_mode(doc, tok, cfg):
    groups = doc.groups()
    hits = {m: 0 for m in MODES}
    total = 0
    for ts, g in groups.items():
        if not g.get("JP") or not g.get("RO"):
            continue
        toks = tokenize_line(tok, g["JP"][0].text)
        if any(t.pos == "UNKNOWN" for t in toks):
            continue
        orig = " ".join(g["RO"][0].text.split())
        total += 1
        for m in MODES:
            if gen(toks, m, cfg) == orig:
                hits[m] += 1
    if total == 0:
        return "split", {"total": 0}
    mode = max(MODES, key=lambda m: hits[m])
    return mode, dict(hits, total=total)


def analyze_song(path, cfg, tok, acoustic_fn=None):
    rec = {"path": path, "file": os.path.basename(path),
           "status": "ok", "notes": [], "changes": [], "conflicts": [],
           "unexplained": []}
    try:
        f = audio_meta._mutagen_open(path)
        rec["duration"] = round(getattr(f.info, "length", 0.0), 2)
        rec["tags"] = {k: str(v)[:80] for k, v in (dict(f.tags or {}) or {}).items()
                       if k.upper() not in ("LYRICS", "UNSYNCEDLYRICS", "LYRIC")}
    except Exception as e:
        rec["status"] = "unreadable"
        rec["notes"].append("mutagen: %s" % e)
        return rec

    field, text = audio_meta.read_lyrics(path)
    if not text:
        rec["status"] = "no_lyrics"
        return rec
    rec["lyric_field"] = field

    doc = lrc.LrcDoc(text)
    rec["counts"] = {}
    for e in doc.entries:
        rec["counts"][e.kind] = rec["counts"].get(e.kind, 0) + 1
    if not doc.has_romaji():
        rec["status"] = "no_romaji"
        rec["notes"].append("歌词里没有罗马音行，仅生成诊断")
        return rec

    mode, mode_stats = detect_mode(doc, tok, cfg) if cfg.long_vowel_mode == "auto" \
        else (cfg.long_vowel_mode, {})
    rec["mode"] = mode
    rec["mode_stats"] = mode_stats

    for ts, g in sorted(doc.groups().items()):
        if not g.get("JP") or not g.get("RO"):
            continue
        jp, ro = g["JP"][0], g["RO"][0]
        toks = tokenize_line(tok, jp.text)
        orig = " ".join(ro.text.split())
        base = gen(toks, mode, cfg)
        if base == orig:
            continue

        unknown = [t.surface for t in toks if t.pos == "UNKNOWN"]
        if unknown:
            rec["notes"].append("%.2fs 未收录读音: %s" % (ts, "・".join(unknown)))

        kw, _spacing = match_variant(toks, orig, mode, cfg)
        if kw:
            rec["changes"].append({"ts": ts, "line_idx": ro.line_idx, "jp": jp.text,
                                   "old": orig, "new": base,
                                   "reason": reason_of(kw)})
            continue

        found = _explain(toks, orig, mode, cfg)
        if found:
            for idx, reading in found:
                t = toks[idx]
                opts = polyphones.candidates(t.surface, t.reading)
                group = "%s|%s" % (t.surface, reading)
                romaji_by = {}
                for rd in opts:
                    trial = [Token(x.surface, rd if i == idx else x.reading, x.pos)
                             for i, x in enumerate(toks)]
                    romaji_by[rd] = gen(trial, mode, cfg)
                rec["conflicts"].append({
                    "ts": ts, "line_idx": ro.line_idx, "jp": jp.text, "orig": orig,
                    "token_index": idx, "surface": t.surface, "pos": t.pos,
                    "dict_reading": t.reading, "file_reading": reading,
                    "options": opts, "group": group, "romaji_by_reading": romaji_by,
                    "tokens": [{"surface": x.surface, "reading": x.reading, "pos": x.pos}
                               for x in toks],
                    "chosen": None,
                })
        else:
            rec["unexplained"].append({"ts": ts, "line_idx": ro.line_idx, "jp": jp.text,
                                       "old": orig, "generated": base,
                                       "reason": "未收录读音: %s" % "・".join(unknown)
                                       if unknown else "候选表未覆盖"})

    if cfg.acoustic and acoustic_fn and (rec["conflicts"] or rec["unexplained"]):
        try:
            acoustic_fn(path, rec)
        except Exception as e:
            rec["notes"].append("acoustic failed: %s" % e)

    _gate(rec, cfg, mode)

    rec["decisions"] = {}
    for c in rec["conflicts"]:
        rec["decisions"].setdefault(c["group"], None)
    return rec


def _gate(rec, cfg, mode):
    """音频与歌词罗马音的差异小 -> 采信歌词；差异大 -> 才交词典/人工。

    差异用「候选里文件读音的 NLL 落后最优候选多少」衡量，绝对值和每モーラ值
    任一超阈值即视为差异大。
    """
    from .romaji import to_kana

    rec.setdefault("suppressed", [])
    conflicts = rec.get("conflicts", [])
    if cfg.decision_mode != "acoustic_gate":
        return

    raised, kept = [], []
    for c in conflicts:
        scores = c.get("ensemble_scores") or c.get("scores") or {}
        file_nll = scores.get(c["file_reading"])
        if not scores or file_nll is None:
            c["unverified"] = True
            raised.append(c)
            continue
        best = min(scores.values())
        gap = max(0.0, file_nll - best)
        toks = [Token(t["surface"], t["reading"], t["pos"]) for t in c["tokens"]]
        n_mora = max(1, len(to_kana(toks)))
        per = gap / n_mora
        c["gate"] = {"gap": round(gap, 2), "per_mora": round(per, 3), "n_mora": n_mora}
        if gap >= cfg.acoustic_gate_abs or per >= cfg.acoustic_gate_per_mora:
            raised.append(c)
        else:
            kept.append(c)

    rec["conflicts"] = raised
    rec["suppressed"] = kept

    # 被采信的读音仍要整行重建，顺带把助词/促音等格式差异修正掉
    raised_lines = {c["line_idx"] for c in raised}
    by_line = {}
    for c in kept:
        if c["line_idx"] in raised_lines:
            continue
        by_line.setdefault(c["line_idx"], []).append(c)
    for line_idx, cs in by_line.items():
        toks = [Token(t["surface"], t["reading"], t["pos"]) for t in cs[0]["tokens"]]
        for c in cs:
            i = c["token_index"]
            toks[i] = Token(toks[i].surface, c["file_reading"], toks[i].pos)
        new = gen(toks, mode, cfg)
        old = cs[0]["orig"]
        if new != old:
            rec["changes"].append({"ts": cs[0]["ts"], "line_idx": line_idx,
                                   "jp": cs[0]["jp"], "old": old, "new": new,
                                   "reason": "格式（读音采信文件）"})


def _explain(toks, orig, mode, cfg):
    """Find token substitutions (1 or 2) that reproduce the file's romaji."""
    def matches(trial):
        kw, _ = match_variant(trial, orig, mode, cfg)
        return kw is not None

    cand_idx = [i for i, t in enumerate(toks)
                if len(polyphones.candidates(t.surface, t.reading)) > 1]
    if not cand_idx:
        return None
    for i in cand_idx:
        for r in polyphones.candidates(toks[i].surface, toks[i].reading):
            if r == toks[i].reading:
                continue
            trial = [Token(x.surface, r if j == i else x.reading, x.pos)
                     for j, x in enumerate(toks)]
            if matches(trial):
                return [(i, r)]
    if len(cand_idx) <= 4:
        for a in range(len(cand_idx)):
            for b in range(a + 1, len(cand_idx)):
                i, j = cand_idx[a], cand_idx[b]
                for ri in polyphones.candidates(toks[i].surface, toks[i].reading):
                    for rj in polyphones.candidates(toks[j].surface, toks[j].reading):
                        if ri == toks[i].reading and rj == toks[j].reading:
                            continue
                        trial = [Token(x.surface,
                                       ri if k == i else (rj if k == j else x.reading), x.pos)
                                 for k, x in enumerate(toks)]
                        if matches(trial):
                            return [(i, ri), (j, rj)]
    return None
