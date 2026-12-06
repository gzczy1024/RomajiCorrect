# -*- coding: utf-8 -*-
"""Configuration for the batch romaji fixer."""
import json
import os
from dataclasses import dataclass, asdict, field

PKG_DIR = os.path.dirname(os.path.abspath(__file__))   # RomajiCorrect/src/romajilrc
SRC_DIR = os.path.dirname(PKG_DIR)                     # RomajiCorrect/src
REPO_DIR = os.path.dirname(SRC_DIR)                    # RomajiCorrect


@dataclass
class Config:
    # 长音处理：auto 按整首歌的文件风格自动选择，split 每个モーラ分写，merge 合并
    long_vowel_mode: str = "auto"
    # 促音标记：quote -> 'k ka
    sokuon_marker: str = "quote"
    # 撥音：n 恒为独立音节
    hatsuon: str = "n"
    # 助词
    particle_ha: str = "wa"
    particle_he: str = "e"
    particle_wo: str = "wo"
    # 决策：先用音频核对歌词里的罗马音，差异大才交词典/人工
    decision_mode: str = "acoustic_gate"    # acoustic_gate | always
    acoustic_gate_abs: float = 8.0          # 绝对 NLL 差
    acoustic_gate_per_mora: float = 0.5     # 每个モーラ的 NLL 差
    # 自动修掉纯格式差异（促音标记、助词、长音风格）
    auto_fix_formatting: bool = True
    # 声学判定：默认 hubert-large（CV11 CER 9.4%），可选集成
    acoustic: bool = True
    # 可选双模型集成：主模型 + 次模型，对候选 NLL 分别归一化后平均
    acoustic_ensemble: bool = False
    model_dir: str = field(default_factory=lambda: os.path.join(
        REPO_DIR, "models", "TKU410410103__hubert-large-japanese-asr"))
    secondary_model_dir: str = field(default_factory=lambda: os.path.join(
        REPO_DIR, "models", "shrippen__kaiwa-kana-ctc"))
    # 写回
    backup: bool = True
    # 额外多音字表（JSON），与内置表合并
    extra_table: str = ""
    # 假名→罗马音映射表（CSV）；留空用 config/kana2romaji.csv
    table_path: str = ""
    lyric_field_preference: tuple = ("LYRICS", "UNSYNCEDLYRICS", "LYRICS-JPN",
                                     "LYRICS-JP", "LYRICS-ZH", "LYRIC")

    @staticmethod
    def load(path=None):
        cfg = Config()
        if path and os.path.exists(path):
            data = json.load(open(path, encoding="utf-8"))
            for k, v in data.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        return cfg

    def to_dict(self):
        d = asdict(self)
        d["lyric_field_preference"] = list(self.lyric_field_preference)
        return d
