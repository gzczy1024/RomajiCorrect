# -*- coding: utf-8 -*-
"""Time the pipeline stages for one song.

用法（在 RomajiCorrect 工程根执行）：
    py src\\bench.py <歌曲路径>
    py src\\bench.py       # 自动在工程根和上级目录里找第一个 *.flac
"""
import glob
import json
import os
import subprocess
import sys
import time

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


from romajilrc.config import Config
from romajilrc.analyze import analyze_song, make_tokenizer
from romajilrc.acoustic import AcousticScorer


def find_song():
    if len(sys.argv) > 1:
        return sys.argv[1]
    parent = os.path.dirname(ROOT)
    for base in (ROOT, parent, os.path.join(parent, "example")):
        hits = sorted(glob.glob(os.path.join(base, "*.flac")))
        if hits:
            return hits[0]
    return None


song = find_song()
if not song or not os.path.exists(song):
    print("找不到要测的歌曲，请显式指定：py bench.py \"路径/歌曲.flac\"")
    sys.exit(2)

cfg = Config()
tok = make_tokenizer()

t0 = time.time()
rec = analyze_song(song, cfg, tok, acoustic_fn=None)   # 解析+比对，不含音频
t1 = time.time()
n_conf = len(rec["conflicts"])
n_keep = len(rec.get("suppressed", []))
dur = rec.get("duration", 0)

sc = AcousticScorer(cfg)
wav = os.path.join(ROOT, "work", "tmp_bench.wav")
os.makedirs(os.path.dirname(wav), exist_ok=True)
if os.path.exists(wav):
    os.remove(wav)
cmd = ["ffmpeg", "-y", "-hide_banner", "-v", "error", "-i", song, "-map", "0:a:0",
       "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav]
t2 = time.time()
r = subprocess.run(cmd, capture_output=True, text=True)
t3 = time.time()
decode_ok = r.returncode == 0 and os.path.exists(wav)

t4 = time.time()
sc._load()
t5 = time.time()

if decode_ok:
    import soundfile as sf
    import torch
    data, sr = sf.read(wav, dtype="float32")
    seg = data[0:8 * sr]
    t6 = time.time()
    inp = sc._proc(seg, sampling_rate=sr, return_tensors="pt")
    with torch.no_grad():
        sc._model(inp.input_values).logits
    t7 = time.time()
    per_window = t7 - t6
else:
    per_window = float("nan")

print(json.dumps({
    "song": os.path.basename(song),
    "model": os.path.basename(cfg.model_dir.rstrip("/\\")),
    "duration_s": round(dur, 1),
    "conflicts": n_conf, "kept": n_keep,
    "parse_diff_s": round(t1 - t0, 2),
    "decode_s": round(t3 - t2, 2),
    "model_load_s": round(t5 - t4, 2),
    "per_8s_window_s": round(per_window, 2),
    "decode_ok": decode_ok,
}, ensure_ascii=False))
