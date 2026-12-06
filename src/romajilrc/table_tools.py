# -*- coding: utf-8 -*-
"""Validate and diff user-edited kana->romaji tables."""
import csv
import io
import os

from . import romaji

HIRA = set(chr(c) for c in range(0x3041, 0x3097))
KATA_ONLY = {"ヵ", "ヶ", "ヴ", "ヷ", "ヸ", "ヹ", "ヺ"}
ROMAJI_OK = set("abcdefghijklmnopqrstuvwxyz'-")


def parse_rows(path):
    """Yield (line_no, kana, romaji, note) for data rows; comments skipped."""
    rows = []
    with io.open(path, "r", encoding="utf-8-sig") as f:
        for i, row in enumerate(csv.reader(f), 1):
            if not row:
                continue
            key = row[0].strip()
            if not key or key.startswith("#") or key.lower() == "kana":
                continue
            romaji_v = row[1].strip() if len(row) > 1 else ""
            rows.append((i, key, romaji_v, row[3].strip() if len(row) > 3 else ""))
    return rows


def validate(path):
    rows = parse_rows(path)
    issues, seen, mine = [], {}, {}
    for line, kana, romaji_v, _note in rows:
        # っ / ん / ー / ヵ / ヶ 由规则处理，不算映射条目
        if kana in romaji._SPECIAL or romaji_v in ("*",):
            continue
        if len(kana) > 1 and not all(ch in HIRA or ch in KATA_ONLY for ch in kana):
            issues.append((line, "键不是假名: %s" % kana))
        elif len(kana) == 1 and kana not in HIRA and kana not in KATA_ONLY:
            issues.append((line, "键不是假名: %s" % kana))
        if not romaji_v:
            issues.append((line, "罗马音为空: %s" % kana))
        elif any(ch not in ROMAJI_OK for ch in romaji_v):
            issues.append((line, "罗马音含非法字符: %s -> %s" % (kana, romaji_v)))
        if kana in seen:
            issues.append((line, "重复键: %s（第 %d 行已定义）" % (kana, seen[kana])))
            continue
        seen[kana] = line
        mine[kana] = romaji_v
    base = romaji.read_table(romaji.default_table_path())
    missing = sorted(set(base) - set(mine))
    extra = sorted(set(mine) - set(base))
    changed = sorted(k for k in set(mine) & set(base) if mine[k] != base[k])
    return {"path": path, "entries": len(mine), "issues": issues,
            "missing": missing, "extra": extra,
            "changed": [(k, base[k], mine[k]) for k in changed]}


def describe(path, limit=40):
    r = validate(path)
    out = []
    out.append("表文件: %s" % r["path"])
    out.append("条目数: %d" % r["entries"])
    out.append("相对内置默认表: 修改 %d / 新增 %d / 缺失 %d"
               % (len(r["changed"]), len(r["extra"]), len(r["missing"])))
    if r["changed"]:
        out.append("  -- 修改的对应关系 --")
        for k, old, new in r["changed"][:limit]:
            out.append("  %s : %s -> %s" % (k, old, new))
        if len(r["changed"]) > limit:
            out.append("  ... 另有 %d 条" % (len(r["changed"]) - limit))
    if r["extra"]:
        out.append("  -- 新增 --")
        for k in r["extra"][:limit]:
            out.append("  %s" % k)
    if r["missing"]:
        out.append("  -- 缺失（这些假名将无法转换，通常要补回） --")
        for k in r["missing"][:limit]:
            out.append("  %s" % k)
    if r["issues"]:
        out.append("  -- 问题 %d 条 --" % len(r["issues"]))
        for line, msg in r["issues"][:limit]:
            out.append("  第 %d 行: %s" % (line, msg))
    return "\n".join(out), r


def self_check():
    """Make sure the default table loads and covers the kana inventory."""
    base = romaji.read_table(romaji.default_table_path())
    need = "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをん"
    return [c for c in need if c not in base]
