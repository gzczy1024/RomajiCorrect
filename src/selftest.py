# -*- coding: utf-8 -*-
"""Validate the polyphone table, the model dir and run a regression on a sample song.

用法（在 RomajiCorrect 工程根执行）：
    py src\\selftest.py
    py src\\selftest.py --sample 歌曲路径
"""
import glob
import os
import sys

# 控制台默认可能是 GBK：统一按 UTF-8 输出，编码不了就替换
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SRC_DIR = os.path.dirname(os.path.abspath(__file__))   # RomajiCorrect/src
ROOT = os.path.dirname(SRC_DIR)                        # 工程根
sys.path.insert(0, SRC_DIR)
# 带上工程内自带的依赖（SudachiPy 等）
for _libdir in (os.path.join(ROOT, "work", "pylibs"),
                os.path.join(os.getcwd(), "work", "pylibs")):
    if os.path.isdir(_libdir) and _libdir not in sys.path:
        sys.path.insert(0, _libdir)


from romajilrc import polyphones
from romajilrc.romaji import kata2hira

KATA = set("アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲンガギグゲゴザジズゼゾダヂヅデドバビブベボパピプペポァィゥェォャュョッー")


def check_readings(table, name):
    bad = []
    for surf, reads in table.items():
        if not reads:
            bad.append((surf, "empty"))
            continue
        if len(set(reads)) != len(reads):
            bad.append((surf, "duplicate: %s" % reads))
        for r in reads:
            if not r:
                bad.append((surf, "empty reading"))
                continue
            if any(ch not in KATA for ch in r):
                bad.append((surf, "non-katakana: %s" % r))
    print("%-8s entries=%d  issues=%d" % (name, len(table), len(bad)))
    for b in bad[:20]:
        print("   !", b)
    return bad


def find_sample():
    if "--sample" in sys.argv:
        i = sys.argv.index("--sample")
        if i + 1 < len(sys.argv):
            return os.path.abspath(sys.argv[i + 1])
    parent = os.path.dirname(ROOT)
    for base in (ROOT, parent, os.path.join(parent, "example")):
        hits = sorted(glob.glob(os.path.join(base, "*.flac")))
        if hits:
            return hits[0]
    return None


def main():
    print("stats:", polyphones.stats())
    bad = check_readings(polyphones.WORDS, "WORDS") + check_readings(polyphones.KANJI, "KANJI")

    probes = ["私", "傍", "何", "人", "生", "行", "空", "月", "日", "時", "間",
              "今", "後", "前", "大", "手", "目", "気", "心", "声", "夢", "影",
              "大人", "今日", "明日", "一人", "二人", "時間", "永遠", "瞬間"]
    miss = [p for p in probes if len(polyphones.candidates(p, "テスト")) <= 1]
    print("probe hit %d/%d" % (len(probes) - len(miss), len(probes)), "missing:", miss)

    from romajilrc.config import Config
    cfg = Config()
    model_ok = os.path.isdir(cfg.model_dir)
    print("model dir:", cfg.model_dir, "OK" if model_ok else "MISSING")

    from romajilrc.analyze import analyze_song, make_tokenizer
    from romajilrc import apply as apply_mod

    sample = find_sample()
    if not sample or not os.path.exists(sample):
        print("REGRESSION SKIP (no sample)")
        return 1 if bad else 0

    print("sample:", sample)
    rec = analyze_song(sample, cfg, make_tokenizer())
    rec["id"] = "regress"
    from romajilrc.review import groups
    gs = groups(rec)
    print("regression: changes=%d conflicts=%d groups=%d unexplained=%d"
          % (len(rec["changes"]), len(rec["conflicts"]), len(gs), len(rec["unexplained"])))
    for k, c, n, agg in gs:
        print("   %-10s options=%s" % (k, [kata2hira(x) for x in c["options"]]))
    _, diffs = apply_mod.build_new_text(rec, cfg)
    print("   apply dry-run lines:", len(diffs))
    ok = (len(rec["changes"]) == 1 and len(rec["conflicts"]) == 11
          and len(gs) == 3 and len(rec["unexplained"]) == 0 and len(diffs) == 4)
    print("   REGRESSION", "PASS" if ok else "CHANGED")
    return 1 if (bad or not ok) else 0


if __name__ == "__main__":
    sys.exit(main())
