# -*- coding: utf-8 -*-
"""CLI: python -m romajilrc {scan,analyze,review,apply,run,full-scan}

也可以直接跑目录：python romajilrc <cmd> ...
"""
import argparse
import csv
import io
import json
import os
import sys
import time

if __package__ in (None, ""):
    # 以脚本方式运行（python romajilrc ... / python romajilrc/__main__.py）
    _HERE = os.path.dirname(os.path.abspath(__file__))
    _PARENT = os.path.dirname(_HERE)
    if _PARENT not in sys.path:
        sys.path.insert(0, _PARENT)
    __package__ = os.path.basename(_HERE)

# 控制台默认可能是 GBK：统一按 UTF-8 输出，编码不了就替换，绝不因打印而崩
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

AUDIO_EXT = (".flac", ".mp3", ".m4a", ".ogg", ".opus", ".aiff", ".wma")


def _bootstrap():
    """Make a repo-local vendor dir importable (sudachipy etc.)."""
    here = os.path.dirname(os.path.abspath(__file__))   # src/romajilrc
    src = os.path.dirname(here)                        # src
    repo = os.path.dirname(src)                        # 工程根
    for p in (os.path.join(repo, "work", "pylibs"),
              os.path.join(os.getcwd(), "work", "pylibs")):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)


_bootstrap()

from .config import Config
from .analyze import analyze_song, make_tokenizer, song_id
from . import audio_meta, apply as apply_mod, lrc, review


def find_audio(root, recursive=True):
    out = []
    skip_dirs = {"review", "slices"}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if not recursive and depth >= 1:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames
                       if not d.startswith("_") and not d.startswith(".")
                       and d not in skip_dirs]
        for fn in filenames:
            if fn.lower().endswith(AUDIO_EXT) and not fn.startswith("."):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def load_records(workdir):
    d = os.path.join(workdir, "songs")
    recs = []
    if not os.path.isdir(d):
        return recs
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".json"):
            recs.append(json.load(io.open(os.path.join(d, fn), encoding="utf-8")))
    return recs


def save_record(workdir, rec):
    d = os.path.join(workdir, "songs")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, rec["id"] + ".json")
    io.open(path, "w", encoding="utf-8").write(json.dumps(rec, ensure_ascii=False, indent=1))
    return path


def cmd_scan(args, cfg):
    files = find_audio(args.input, not getattr(args, "no_recursive", False))
    print("found %d audio files under %s" % (len(files), args.input))
    for p in files:
        rel = os.path.relpath(p, args.input)
        try:
            field, text = audio_meta.read_lyrics(p)
        except Exception as e:
            print("  [ERR ] %s: %s" % (rel, e))
            continue
        if not text:
            print("  [----] %s  (no lyric tag)" % rel)
            continue
        doc = lrc.LrcDoc(text)
        c = {}
        for e in doc.entries:
            c[e.kind] = c.get(e.kind, 0) + 1
        print("  [%s] %-46s %-10s JP=%-3d RO=%-3d CN=%d" %
              ("OK  " if c.get("RO") else "noRO", rel[:46], field,
               c.get("JP", 0), c.get("RO", 0), c.get("CN", 0)))


def cmd_analyze(args, cfg):
    os.makedirs(args.workdir, exist_ok=True)
    io.open(os.path.join(args.workdir, "config.json"), "w", encoding="utf-8").write(
        json.dumps(cfg.to_dict(), ensure_ascii=False, indent=1))
    files = find_audio(args.input, not getattr(args, "no_recursive", False))
    if args.limit:
        files = files[:args.limit]
    tok = make_tokenizer()

    scorer = None
    model_tag = None
    if cfg.acoustic and not args.no_acoustic:
        from .acoustic import AcousticScorer, EnsembleAcousticScorer
        scorer = (EnsembleAcousticScorer(cfg)
                  if getattr(cfg, "acoustic_ensemble", False)
                  else AcousticScorer(cfg))
        model_tag = scorer.model_tag

    t0 = time.time()
    for i, p in enumerate(files, 1):
        sid = song_id(p, args.input)
        rel = os.path.relpath(p, args.input)
        cached = os.path.join(args.workdir, "songs", sid + ".json")
        st = os.stat(p)
        if os.path.exists(cached) and not args.force:
            old = json.load(io.open(cached, encoding="utf-8"))
            same_model = (model_tag is None
                          or old.get("acoustic_model") == model_tag)
            if (old.get("source_size") == st.st_size
                    and old.get("source_mtime") == int(st.st_mtime)
                    and same_model):
                print("[%d/%d] %s  (cached)" % (i, len(files), rel))
                continue

        ac_fn = None
        if scorer is not None:
            ac_fn = lambda path, rec, _s=scorer, _w=args.workdir, _sid=sid: _s.score_song(
                path, rec, os.path.join(_w, "tmp", _sid))
        print("[%d/%d] %s" % (i, len(files), rel), end="", flush=True)
        rec = analyze_song(p, cfg, tok, acoustic_fn=ac_fn)
        acoustic_failed = any(n.startswith(("acoustic failed", "secondary acoustic failed"))
                              for n in rec.get("notes", []))
        if model_tag and not acoustic_failed:
            rec["acoustic_model"] = model_tag
        from . import romaji as _romaji
        rec["table"] = {"name": os.path.basename(_romaji.TABLE_PATH),
                        "sha1": _romaji.TABLE_SHA1}
        rec["id"] = sid
        rec["rel"] = rel
        rec["source_size"] = st.st_size
        rec["source_mtime"] = int(st.st_mtime)
        save_record(args.workdir, rec)
        print("  %s changes=%d conflicts=%d unexplained=%d" %
              (rec["status"], len(rec.get("changes", [])), len(rec.get("conflicts", [])),
               len(rec.get("unexplained", []))))

    print("done in %.1fs -> %s" % (time.time() - t0, args.workdir))


def cmd_full_scan(args, cfg):
    """全曲扫描：逐句识别音频，生成罗马音并和现有 LRC 比对。"""
    from . import fullscan
    from .acoustic import AcousticScorer

    files = find_audio(args.input, not getattr(args, "no_recursive", False))
    if args.limit:
        files = files[:args.limit]
    outdir = os.path.join(args.workdir, "asr")
    os.makedirs(outdir, exist_ok=True)
    scorer = AcousticScorer(cfg)
    rows = []
    t0 = time.time()

    for i, p in enumerate(files, 1):
        sid = song_id(p, args.input)
        rel = os.path.relpath(p, args.input)
        print("[%d/%d] %s" % (i, len(files), rel), end="", flush=True)
        try:
            rec = fullscan.scan_song(
                p, cfg, scorer, os.path.join(args.workdir, "tmp", sid),
                outdir, sid=sid)
        except Exception as e:
            print("  ERROR %s" % e)
            continue
        s = rec.get("summary")
        if s:
            print("  lines=%d ok=%d check=%d diff=%d mean=%s" %
                  (s["lines"], s["ok"], s["check"], s["diff"], s["mean_similarity"]))
            for x in rec["lines"]:
                rows.append({
                    "song": rel,
                    "ts": x["ts"],
                    "jp": x["jp"],
                    "lrc_romaji": x["lrc_romaji"],
                    "asr_kana": x["asr_kana"],
                    "asr_romaji": x["asr_romaji"],
                    "similarity": x["similarity"],
                    "status": x["status"],
                })
        else:
            print("  %s" % rec.get("status"))

    csv_path = os.path.join(outdir, "asr_report.csv")
    fields = ["song", "ts", "jp", "lrc_romaji", "asr_kana",
              "asr_romaji", "similarity", "status"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fo:
        w = csv.DictWriter(fo, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print("done in %.1fs -> %s" % (time.time() - t0, outdir))


def cmd_review(args, cfg):
    recs = load_records(args.workdir)
    if not recs:
        print("no records; run analyze first")
        return
    master = review.render_all(recs, args.workdir)
    print("master:", master)
    if args.interactive:
        n = review.run_interactive(recs, args.workdir)
        for r in recs:
            save_record(args.workdir, r)
        # 交互结果写回后再生成一次，页面上的「选用」标记才与记录一致
        print("master:", review.render_all(recs, args.workdir))
        print("decisions recorded:", n)


def cmd_apply(args, cfg):
    recs = load_records(args.workdir)
    if not recs:
        print("no records; run analyze first")
        return
    corrections = {}
    if getattr(args, "corrections", None):
        data = json.load(io.open(args.corrections, encoding="utf-8"))
        corrections = data.get("songs", data)
    total = 0
    for r in recs:
        c = corrections.get(r["id"]) or corrections.get(r["file"]) or {}
        if c:
            r.setdefault("decisions", {}).update(c.get("decisions") or {})
            r["line_overrides"] = c.get("line_overrides") or {}
        res = apply_mod.apply_song(r, cfg, dry_run=args.dry_run)
        if res["status"] == "unchanged":
            print("  [skip] %s" % r["file"])
            continue
        total += len(res["diffs"])
        print("  [%s] %s  %d line(s)" % (res["status"], r["file"], len(res["diffs"])))
        for d in res["diffs"]:
            print("      - %s" % d["old"])
            print("      + %s" % d["new"])
    print("%s: %d line(s) total" % ("DRY RUN" if args.dry_run else "WRITTEN", total))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="romajilrc", description="批量修正日语歌词罗马音")
    ap.add_argument("--workdir", default=None, help="默认 <input>/_romajilrc")
    ap.add_argument("--config", default=None, help="config.json 路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("scan", "analyze", "review", "apply", "run", "full-scan"):
        p = sub.add_parser(name)
        p.add_argument("--input", required=True, help="音频目录")
        p.add_argument("--no-recursive", action="store_true",
                       help="只处理顶层文件，不进入子文件夹")
        if name != "full-scan":
            p.add_argument("--extra-table", default=None,
                           help="额外多音字表 JSON：{\"words\":{...},\"kanji\":{...}}")
            p.add_argument("--table", default=None,
                           help="假名→罗马音映射表 CSV（默认 config/kana2romaji.csv）")
        if name in ("analyze", "full-scan"):
            p.add_argument("--limit", type=int, default=0)
            p.add_argument("--model-dir", default=None,
                           help="声学模型目录（默认 config 中的 model_dir）")
        if name == "analyze":
            p.add_argument("--force", action="store_true")
            p.add_argument("--no-acoustic", action="store_true")
            p.add_argument("--ensemble", action="store_true",
                           help="启用主模型 + 次模型集成（更慢）")
            p.add_argument("--no-ensemble", action="store_true",
                           help="只使用主模型（默认）")
        if name == "review":
            p.add_argument("--interactive", action="store_true")
        if name == "apply":
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--corrections", default=None,
                           help="复核页保存的 romaji_review.json")

    p = sub.add_parser("check-table", help="校验并对比映射表")
    p.add_argument("--table", default=None)

    args = ap.parse_args(argv)
    cfg = Config.load(args.config)
    if args.cmd in ("analyze", "full-scan") and getattr(args, "model_dir", None):
        cfg.model_dir = os.path.abspath(args.model_dir)
    if args.cmd == "analyze" and getattr(args, "ensemble", False):
        cfg.acoustic_ensemble = True
    if args.cmd == "analyze" and getattr(args, "no_ensemble", False):
        cfg.acoustic_ensemble = False

    from . import romaji
    info = romaji.reload_table(getattr(args, "table", None) or cfg.table_path or None)

    if args.cmd == "check-table":
        from . import table_tools
        text, r = table_tools.describe(info["path"])
        print(text)
        # 缺失视为用户有意删减，不算错；只有重复键/非法字符等真问题才报非零
        return 0 if not r["issues"] else 1

    print("mapping table: %s (%d entries, sha=%s)"
          % (os.path.basename(info["path"]), info["entries"], info["sha1"]))
    try:
        from . import table_tools
        _v = table_tools.validate(info["path"])
        if _v["issues"]:
            print("  ! 映射表有 %d 个问题，建议先跑 check-table" % len(_v["issues"]))
        elif _v["missing"]:
            print("  · 映射表少了 %d 条（若有意删减可忽略）" % len(_v["missing"]))
    except Exception:
        pass
    args.input = os.path.abspath(args.input)
    args.workdir = os.path.abspath(args.workdir or os.path.join(args.input, "_romajilrc"))

    extra = getattr(args, "extra_table", None) or cfg.extra_table
    if extra:
        from . import polyphones
        n = polyphones.load_extra(extra)
        print("extra table: +%d readings from %s" % (n, extra))

    if args.cmd == "scan":
        cmd_scan(args, cfg)
    elif args.cmd == "analyze":
        cmd_analyze(args, cfg)
    elif args.cmd == "full-scan":
        cmd_full_scan(args, cfg)
    elif args.cmd == "review":
        cmd_review(args, cfg)
    elif args.cmd == "apply":
        cmd_apply(args, cfg)
    elif args.cmd == "run":
        cmd_analyze(argparse.Namespace(input=args.input, workdir=args.workdir,
                                       limit=0, force=False, no_acoustic=False,
                                       no_recursive=getattr(args, "no_recursive", False)), cfg)
        cmd_review(argparse.Namespace(input=args.input, workdir=args.workdir,
                                      interactive=False), cfg)


if __name__ == "__main__":
    sys.exit(main())
