# -*- coding: utf-8 -*-
"""Optional acoustic check of competing readings (CTC, CPU, no separation)."""
import copy
import difflib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import replace

os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")


def _norm_romaji(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


def _romaji_similarity(a, b):
    return difflib.SequenceMatcher(None, _norm_romaji(a), _norm_romaji(b)).ratio()


class AcousticScorer(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self._proc = None
        self._model = None
        self._vocab = None
        self._blank = None

    @property
    def model_tag(self):
        return os.path.basename(self.cfg.model_dir.rstrip("/\\"))

    # -- lazy model -------------------------------------------------------
    def _load(self):
        if self._model is not None:
            return
        import torch
        from transformers import AutoProcessor, AutoModelForCTC
        md = self.cfg.model_dir
        if not os.path.isdir(md):
            raise RuntimeError("model dir not found: %s" % md)
        self._proc = AutoProcessor.from_pretrained(md, local_files_only=True)
        # 兼容 bf16/fp16 权重（如 kaiwa-kana-ctc），CPU 推理统一转 float32
        self._model = AutoModelForCTC.from_pretrained(
            md, local_files_only=True).float().eval()
        torch.set_num_threads(min(8, os.cpu_count() or 4))
        self._vocab = self._proc.tokenizer.get_vocab()
        self._blank = self._model.config.pad_token_id
        self._torch = torch

    # -- audio ------------------------------------------------------------
    def _decode(self, path, workdir):
        os.makedirs(workdir, exist_ok=True)
        dst = os.path.join(workdir, "audio16k.wav")
        if os.path.exists(dst):
            return dst
        cmd = ["ffmpeg", "-y", "-hide_banner", "-v", "error", "-i", path,
               "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", dst]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(dst):
            raise RuntimeError("decode failed: %s" % (r.stderr or "").strip()[:200])
        return dst

    # -- scoring ----------------------------------------------------------
    def score_song(self, path, rec, workdir):
        self._load()
        import soundfile as sf
        import torch
        import torch.nn.functional as F
        from .romaji import Token, to_kana, to_romaji

        wav = self._decode(path, workdir)
        data, sr = sf.read(wav, dtype="float32", always_2d=False)

        # 同一行可能有多个待查词：一次前向，多个候选共用发射矩阵
        by_ts = {}
        for c in rec["conflicts"]:
            by_ts.setdefault(c["ts"], []).append(c)
        ts_list = sorted(by_ts)

        for ts in ts_list:
            start = max(0.0, ts - 0.25)
            end = start + 8.0
            nxt = [t for t in ts_list if t > ts]
            if nxt:
                end = min(end, nxt[0] - 0.1)
            seg = data[int(start * sr):int(end * sr)]
            if len(seg) < sr // 2:
                continue
            inp = self._proc(seg, sampling_rate=sr, return_tensors="pt")
            with torch.no_grad():
                logits = self._model(inp.input_values).logits
            lp = F.log_softmax(logits, dim=-1).transpose(0, 1)

            for c in by_ts[ts]:
                toks = [Token(t["surface"], t["reading"], t["pos"]) for t in c["tokens"]]
                scores = {}
                for rd in c["options"]:
                    trial = [Token(t.surface, rd if i == c["token_index"] else t.reading, t.pos)
                             for i, t in enumerate(toks)]
                    kana = to_kana(trial)
                    ids = [self._vocab[ch] for ch in kana if ch in self._vocab]
                    if not ids:
                        continue
                    tgt = torch.tensor([ids], dtype=torch.long)
                    with torch.no_grad():
                        v = float(F.ctc_loss(lp, tgt, torch.tensor([lp.shape[0]]),
                                             torch.tensor([len(ids)]), blank=self._blank,
                                             reduction="sum", zero_infinity=True).item())
                    scores[rd] = round(v, 2)
                if not scores:
                    continue
                ranked = sorted(scores.items(), key=lambda kv: kv[1])
                c["scores"] = scores
                c["acoustic_best"] = ranked[0][0]
                c["acoustic_margin"] = round(ranked[1][1] - ranked[0][1], 2) if len(ranked) > 1 else None
                c["romaji_by_reading"] = {
                    rd: to_romaji([Token(t.surface, rd if i == c["token_index"] else t.reading, t.pos)
                                   for i, t in enumerate(toks)]) for rd in c["options"]}
        # 无法解释的差异：对整句做识别，比较「文件罗马音」与「词典生成罗马音」
        unexp = rec.get("unexplained", [])
        unexp_ts = sorted({u["ts"] for u in unexp})
        if unexp_ts:
            from .romaji import kana_to_romaji
            all_ts = sorted(set(ts_list) | set(unexp_ts))
            for ts in unexp_ts:
                start = max(0.0, ts - 0.25)
                end = start + 8.0
                nxt = [t for t in all_ts if t > ts]
                if nxt:
                    end = min(end, nxt[0] - 0.1)
                seg = data[int(start * sr):int(end * sr)]
                if len(seg) < sr // 2:
                    continue
                inp = self._proc(seg, sampling_rate=sr, return_tensors="pt")
                with torch.no_grad():
                    logits = self._model(inp.input_values).logits
                kana = self._proc.tokenizer.decode(torch.argmax(logits, dim=-1)[0])
                variants = {m: kana_to_romaji(kana, long_vowel=m)
                            for m in ("split", "merge", "strip")}
                for u in [x for x in unexp if x["ts"] == ts]:
                    fsim = max(_romaji_similarity(v, u["old"]) for v in variants.values())
                    gsim = max(_romaji_similarity(v, u["generated"]) for v in variants.values())
                    u["asr_kana"] = kana
                    u["asr_romaji"] = variants["split"]
                    u["acoustic_scores"] = {
                        "file": round(fsim, 3),
                        "generated": round(gsim, 3),
                    }
                    u["acoustic_best"] = "file" if fsim >= gsim else "generated"
                    u["acoustic_margin"] = round(abs(fsim - gsim), 3)

        rec["acoustic_windows"] = len(set(ts_list) | set(unexp_ts))
        rec["acoustic_model"] = os.path.basename(self.cfg.model_dir.rstrip("/\\"))

    def transcribe_segments(self, path, segments, workdir):
        """整首解码一次，返回每个 (start,end) 片段的贪心 CTC 识别文本。"""
        self._load()
        import soundfile as sf
        import torch

        wav = self._decode(path, workdir)
        data, sr = sf.read(wav, dtype="float32", always_2d=False)
        out = []
        for start, end in segments:
            a = max(0, int(start * sr))
            b = min(len(data), int(end * sr))
            if b - a < sr // 10:
                out.append("")
                continue
            inp = self._proc(data[a:b], sampling_rate=sr, return_tensors="pt")
            with torch.no_grad():
                logits = self._model(inp.input_values).logits
            ids = torch.argmax(logits, dim=-1)[0]
            out.append(self._proc.tokenizer.decode(ids))
        return out


class EnsembleAcousticScorer(object):
    """主模型 + 次模型；每个模型先按自身最低 NLL 归一化，再平均候选差距。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.primary = AcousticScorer(cfg)
        self.secondary = None
        md = cfg.secondary_model_dir
        if (getattr(cfg, "acoustic_ensemble", False) and md
                and os.path.isdir(md)
                and os.path.abspath(md) != os.path.abspath(cfg.model_dir)):
            self.secondary = AcousticScorer(replace(cfg, model_dir=md))

    @property
    def model_tag(self):
        if self.secondary is None:
            return self.primary.model_tag
        return self.primary.model_tag + "+" + self.secondary.model_tag

    def score_song(self, path, rec, workdir):
        self.primary.score_song(path, rec, workdir)
        if self.secondary is None:
            return

        primary_scores = {}
        primary_best = {}
        for c in rec.get("conflicts", []):
            primary_scores[c["group"]] = dict(c.get("scores") or {})
            primary_best[c["group"]] = c.get("acoustic_best")
        primary_unexp = copy.deepcopy(rec.get("unexplained", []))
        primary_tag = rec.get("acoustic_model") or self.primary.model_tag

        try:
            self.secondary.score_song(path, rec, workdir)
        except Exception as e:
            rec.setdefault("notes", []).append("secondary acoustic failed: %s" % e)
            rec["acoustic_model"] = primary_tag
            return

        rec["unexplained"] = primary_unexp
        secondary_tag = rec.get("acoustic_model") or self.secondary.model_tag
        for c in rec.get("conflicts", []):
            ps = primary_scores.get(c["group"]) or {}
            ss = c.get("scores") or {}
            if not ps or not ss:
                continue
            pmin = min(ps.values())
            smin = min(ss.values())
            pg = {k: v - pmin for k, v in ps.items()}
            sg = {k: v - smin for k, v in ss.items()}
            keys = [k for k in pg if k in sg]
            if not keys:
                continue
            ens = {k: (pg[k] + sg[k]) / 2.0 for k in keys}
            ranked = sorted(ens.items(), key=lambda kv: kv[1])
            c["scores_primary"] = ps
            c["scores_secondary"] = ss
            c["ensemble_scores"] = {k: round(v, 2) for k, v in ens.items()}
            c["scores"] = ps
            c["acoustic_best_primary"] = primary_best.get(c["group"])
            c["acoustic_best_secondary"] = c.get("acoustic_best")
            c["acoustic_best"] = ranked[0][0]
            c["acoustic_margin"] = (round(ranked[1][1] - ranked[0][1], 2)
                                    if len(ranked) > 1 else None)
        rec["acoustic_model"] = primary_tag + "+" + secondary_tag
