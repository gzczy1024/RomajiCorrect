# RomajiCorrect / romajilrc

批量修正音频内嵌歌词里的日语罗马音。程序从音频元数据读取带时间戳的歌词，按
「SudachiPy 词典 + 假名映射表 + 书写习惯规则」重新生成罗马音，可选地用 CTC 声学模型
核对文件里的读音，冲突处交人工复核，最后原地写回同一个歌词标签。

不依赖人声分离；声学校验只用于提示，不作为最终依据。

```
音频标签 ──► LRC 解析 ──► 分词/读音 ──► 规则重建 ──► 声学 gate ──► 复核页/人工决策 ──► 写回标签
```

## 目录

- [功能概览](#功能概览)
- [环境要求](#环境要求)
- [快速开始](#快速开始)
- [命令详解](#命令详解)
- [状态目录与缓存](#状态目录与缓存)
- [判定逻辑](#判定逻辑)
- [声学校验](#声学校验)
- [配置](#配置)
- [假名映射表](#假名映射表)
- [多音字候选表](#多音字候选表)
- [项目结构](#项目结构)
- [自检](#自检)
- [已知限制](#已知限制)
- [常见问题](#常见问题)

## 功能概览

- 支持 `.flac .mp3 .m4a .ogg .opus .aiff .wma` 的歌词标签读取与写回；`.wav` 没有通用标签，不支持。
- 自动识别并统一书写习惯差异：促音、助词 `は/へ`、`を`、`ぢづ`、数字、长音分写/合并、标点空格。
- 词典读音与歌词不一致时，用多音字候选表解释差异；可用声学模型判断是「文件写错」还是「词典默认读音不对」。
- 生成可直接试听的 HTML 复核页；也支持终端交互逐条决策。
- 写回前自动生成 `.bak`，写回后做标签回读校验；音频流不被改动。
- `analyze` 默认使用 **hubert-large** 主模型（假名输出，CV11 CER 9.4%）；
  可选 `--ensemble` 叠加 `kaiwa-kana-ctc` 次模型，各候选 NLL 归一化后平均。
- `full-scan` 全曲扫描：直接用主模型识别整首歌，生成罗马音 LRC，并与现有罗马音逐句比对。

## 环境要求

| 依赖 | 说明 |
|---|---|
| Python 3.10+ | 运行环境 |
| `ffmpeg` | 必须在 `PATH` 中；用于切复核片段、解码 16 kHz 单声道音频 |
| `mutagen` | 标签读写（FLAC / ID3 / MP4 / Ogg） |
| SudachiPy + 词典 | 放在 `work/pylibs/`（约 202 MB），启动时自动加入 `sys.path` |
| `torch` / `transformers` / `soundfile` | 仅声学校验需要 |
| 声学主模型 | `models/TKU410410103__hubert-large-japanese-asr`（约 1.26 GB，假名 CTC） |
| 声学次模型 | `models/shrippen__kaiwa-kana-ctc`（约 631 MB，可选集成） |

`models/` 与 `work/pylibs/` 体积较大，Git 仓库不提交。请从本仓库 Releases 下载模型并解压到
`models/`；`work/pylibs/` 可放入 `sudachipy`、`sudachidict_core`、`torchaudio`、`demucs`
等依赖，或直接在 Python 环境中安装。`mutagen`、`torch`、`transformers`、`soundfile`
使用当前 Python 环境中的安装。

在新机器上从零复现的等价依赖：

```powershell
python -m pip install mutagen
python -m pip install torch transformers soundfile   # 仅声学校验需要
```

没有模型或不想跑声学时加 `--no-acoustic`；用 `--model-dir` 或 `--config` 里的
`model_dir` 可以切换模型。

## 快速开始

**命令以工程根（本 README 所在目录）为工作目录：**

```powershell
cd RomajiCorrect

# 1) 先看歌词情况（可选）
py src\romajilrc scan --input "D:\Music\Japanese"

# 1b) 全曲扫描（可选）：直接用模型识别音频生成罗马音，并与 LRC 比对
py src\romajilrc full-scan --input "D:\Music\Japanese"

# 2) 分析：解析、重建、定位冲突
py src\romajilrc analyze --input "D:\Music\Japanese"

# 3) 生成 HTML 总校对页（打开 <音乐目录>\_romajilrc\review\all.html）
py src\romajilrc review --input "D:\Music\Japanese"

# 4) 在总校对页修改后点「保存校对数据」，得到 romaji_review.json
# 5) 先看 diff，再写回（带校对文件时以人工修改为准）
py src\romajilrc apply --input "D:\Music\Japanese" --corrections romaji_review.json --dry-run
py src\romajilrc apply --input "D:\Music\Japanese" --corrections romaji_review.json
```

一条命令跑完「分析 + 复核页」：

```powershell
py src\romajilrc run --input "D:\Music\Japanese"
```

也可以在父目录把包目录当脚本执行：

```powershell
py RomajiCorrect\src\romajilrc --help
```

默认**递归处理子文件夹**，`--input` 指到最上层即可；加 `--no-recursive` 只处理顶层。
以 `_`、`.` 开头的目录会被跳过，所以 `_romajilrc/` 不会再次被抓取。

> `--input` 请指向音乐目录，不要指向工程根；否则会递归进 `work/`、`src/` 等工程目录。

## 命令详解

```
py src\romajilrc [全局选项] <命令> [命令选项]
```

全局选项必须写在命令前面：

| 选项 | 说明 |
|---|---|
| `--config PATH` | 指定配置文件；默认读取当前工作目录的 `config.json`（如果存在） |
| `--workdir PATH` | 状态目录；默认 `<input>/_romajilrc` |

### `scan`

只扫描并统计歌词结构，不生成结果。

```
py src\romajilrc scan --input 音乐目录
```

输出示例：

```
found 1 audio files under ...
  [OK  ] sample.flac    lyrics    JP=46  RO=46  CN=46
```

状态含义：`OK` 有罗马音行；`noRO` 没有罗马音行；`no lyric tag` 没有歌词标签；`ERR` 读取失败。

### `analyze`

解析歌词、重建罗马音、定位格式差异与读音冲突，写入 `songs/<id>.json`。

| 选项 | 说明 |
|---|---|
| `--limit N` | 只处理前 N 首（调试用） |
| `--force` | 忽略缓存，强制重算 |
| `--no-acoustic` | 不加载声学模型 |
| `--ensemble` | 启用主模型 + 次模型集成（更慢） |
| `--no-ensemble` | 只加载主模型（默认） |
| `--model-dir DIR` | 临时指定主模型目录（默认 `models/TKU410410103__hubert-large-japanese-asr`） |
| `--extra-table FILE` | 追加多音字候选，见[多音字候选表](#多音字候选表) |
| `--table FILE` | 临时指定假名映射表 |
| `--no-recursive` | 只处理顶层文件 |

### `full-scan`

全曲扫描模式：不依赖词典读音，直接用声学模型识别音频，生成罗马音歌词，再与 LRC 里的
罗马音逐句比对。

```powershell
py src\romajilrc full-scan --input "D:\Music\Japanese"
py src\romajilrc full-scan --input "D:\Music\Japanese" --model-dir models\shrippen__kaiwa-kana-ctc
```

| 选项 | 说明 |
|---|---|
| `--limit N` | 只处理前 N 首 |
| `--model-dir DIR` | 指定声学模型目录 |
| `--no-recursive` | 只处理顶层文件 |

流程：

1. 读取音频标签里的 LRC；没有标签时回退到音频同名的 `.lrc` 文件。按每个日文行的时间戳切出音频片段（最多 12 秒）。
2. 模型逐句贪心识别，得到发音假名。
3. 用内置假名表把识别结果转成罗马音（同时尝试长音分写/合并/省略）。
4. 与同一时间戳的罗马音行做归一化比较（忽略空格、促音符号、标点）。
5. 输出每句相似度和 `ok / check / diff` 状态。

产物：

```
<workdir>/asr/<id>.json          # 逐句结果、相似度、模型名
<workdir>/asr/<id>.lrc           # 模型生成的罗马音 LRC
<workdir>/asr/asr_report.csv     # 所有歌曲汇总，可直接用 Excel 打开
```

> 该模式不读写 `songs/` 缓存，每次都会重新识别。模型在演唱混音上的识别率有限，
> 结果适合用来定位「疑似读错」的行，不能直接当作最终歌词。

### `review`

生成 HTML 复核页；加 `--interactive` 在终端逐条播放切片并选读音。

```
py src\romajilrc review --input 音乐目录
py src\romajilrc review --input 音乐目录 --interactive
```

产物：

- `<workdir>/review/all.html`：**总校对页**，批量处理的所有歌曲按顺序合并在一页，顶部有歌曲导航和保存按钮。
- `<workdir>/review/<id>.html`：单曲页，保留作为分页查看/分享。

总校对页可直接编辑：

- 「多音字待决」每组下方有一行编辑器：下拉框选择候选读音，或选「自定义读音」后输入片假名。
- 「无法解释的差异」下方有一行整行罗马音输入框；只有勾选「采纳」才会写回，不勾选则保留原 LRC 行。
- 点顶部「保存校对数据」会下载 `romaji_review.json`，结构为
  `{"version":1,"songs":{<歌曲id>:{decisions:{...},line_overrides:{...}}}}`。
- 把该文件交给 `apply --corrections` 即可应用；未改动的项不会写入。

### `apply`

按自动改动和人工决策重建受影响的行，写回原歌词标签。

| 选项 | 说明 |
|---|---|
| `--dry-run` | 只打印 old/new，不写文件 |
| `--corrections` | 复核页保存的 `romaji_review.json`；其中的决策与整行修改优先 |

写回行为：

- 只修改歌词标签的值，其它标签、封面、音频流不变。
- 默认先生成 `<音频>.bak`（已存在则不覆盖）。
- 写回后调用 `verify_roundtrip()` 回读比对，失败会报告 `verify_failed`。
- 对所有「自动改动」行和多音字行整行重建，因此即使某组没有决策，该行的助词/促音写法也会被规范化。
- `--corrections` 里的 `line_overrides` 在最后应用，直接替换该行罗马音，优先级最高。

### `check-table`

校验并对比假名映射表，不处理音频。

```
py src\romajilrc check-table
```

只有重复键、非法字符等问题才返回非零；「缺失」只提示，不影响退出码。

### `run`

等价于 `analyze` + `review`（非交互），固定使用声学校验、不使用缓存。

## 状态目录与缓存

默认状态目录是 `<input>/_romajilrc/`：

```
_romajilrc/
  config.json          # 本次使用的配置快照
  songs/<id>.json      # 每首的分析结果、候选评分、人工决策
  review/all.html      # 总校对页（所有歌曲合并）
  review/<id>.html     # 单曲页
  review/slices/<id>/  # 复核页试听切片
  asr/<id>.json        # 全曲扫描逐句结果
  asr/<id>.lrc         # 全曲扫描生成的罗马音歌词
  asr/asr_report.csv   # 全曲扫描汇总表
  tmp/<id>/            # 声学校验的 16k 单声道 wav（可删）
```

`<id>` 由「文件相对路径的 SHA1 前 10 位 + 文件名 slug」组成，所以不同子目录下的同名文件不会冲突。

`analyze` 会比较缓存记录里的 `source_size`、`source_mtime` 和 `acoustic_model`；
都没变就跳过。`--force` 强制重算。

## 判定逻辑

### 1. 书写习惯差异（自动改）

同一行会尝试多种写法组合，只要有一种能完全复现文件里的罗马音，就判为格式差异而不是读音冲突：

| 维度 | 尝试的写法 |
|---|---|
| 助词 | `は=wa / ha`，`へ=e / he` |
| `を` | `wo / o` |
| 促音 | `'k ka`（默认）、`'s` 简写、`kka` 合并、完全省略 |
| `ぢづ` | `ji/zu` 或 `di/du` |
| 数字 | 罗马字或阿拉伯数字 |
| 长音 | 分写 / 合并 / 省略 `ー` |
| 标点空格 | 统一空格与全半角标点 |

### 2. 读音冲突

如果所有写法组合都对不上，就在多音字候选表里找 1～2 个 token 的替换读音，看能否复现文件写法。
能找到的记为「多音字待决」，进入复核页；找不到的记为「无法解释」，只报告、不修改。

### 3. 声学 gate（默认 `decision_mode: "acoustic_gate"`）

对每个冲突候选计算整行 CTC NLL，令：

```
gap = NLL(文件读音) − NLL(最优候选)
```

满足任一条件才判为「音频与歌词差异大」，进入人工待决：

```
gap ≥ acoustic_gate_abs          (默认 8.0)
或 gap / モーラ数 ≥ acoustic_gate_per_mora (默认 0.5)
```

否则**采信歌词**：只把该行按文件读音整行重建（顺带修正格式），并在复核页的
「按音频采信歌词」里备查。

没有声学结果时（`--no-acoustic` 或音频解码失败），冲突标为「未验证」直接进入待决。
把 `decision_mode` 设为 `"always"` 可退回旧行为：只要词典与歌词不同就交人工。

### 4. 决策文件

`songs/<id>.json` 里的 `decisions`：

```json
"decisions": {
  "私|ワタシ": "ワタシ",     // 已决策
  "10|ジュウ": null,         // 未决策 = 保持文件原读音
  "傍|ソバ": null
}
```

`null` 表示保持文件里的读音（该行只做格式修正）。也可以直接编辑 JSON 代替交互。

复核页保存的 `romaji_review.json` 在此基础上增加整行修改：

```json
{
  "version": 1,
  "songs": {
    "<歌曲id>": {
      "decisions": {"私|ワタシ": "ワタクシ"},
      "line_overrides": {"100": "整行罗马音"}
    }
  }
}
```

`line_overrides` 以 LRC 行号（`line_idx`）为键，直接替换该行罗马音，优先级高于读音重建。

## 声学校验

默认主模型是 [`TKU410410103/hubert-large-japanese-asr`](https://huggingface.co/TKU410410103/hubert-large-japanese-asr)：

- HuBERT large，权重约 1.26 GB，只输出平假名。
- 模型卡：Common Voice 11 CER **9.40%**，ReazonSpeech CER 23.22%。

可选次模型 [`shrippen/kaiwa-kana-ctc`](https://huggingface.co/shrippen/kaiwa-kana-ctc)：

- 316M 参数，发音平假名 CTC，权重约 631 MB，模型卡 CER 22.1%。
- 用 `--ensemble` 时才会加载；对候选 NLL 先按模型归一化再平均。

模型权重是 float16 存储，CPU 加载时会自动转成 float32。

- 「多音字待决」按候选读音计算整行 CTC NLL，取最低者作为声学倾向。
- 「无法解释的差异」对整句做一次识别，把识别假名转成罗马音后，分别与文件罗马音、
  词典生成罗马音计算相似度，得分高者记为更接近，结果写入复核页。
- 每个待查时间戳截取 8 秒窗口（自动截到下一个时间戳前），同一时间戳上的多个待查词共用一次前向。
- 计费单位是**行/窗口**而不是冲突数；多个候选复用同一份发射矩阵。
- 运行时设置 `TRANSFORMERS_OFFLINE=1` / `HF_HUB_OFFLINE=1`，不会联网。
- CPU 线程数取 `min(8, os.cpu_count())`。
- 切换默认模型后，旧缓存会因为记录里的 `acoustic_model` 不一致而自动重算。

声学推理默认在 CPU 上运行，未内置 GPU / Vulkan 加速。

## 配置

配置是 JSON，可放在工作目录作为 `config.json`，或用 `--config` 指定：

```json
{
  "long_vowel_mode": "auto",
  "particle_ha": "wa",
  "particle_he": "e",
  "decision_mode": "acoustic_gate",
  "acoustic_gate_abs": 8.0,
  "acoustic_gate_per_mora": 0.5,
  "acoustic": true,
  "acoustic_ensemble": false,
  "backup": true,
  "model_dir": "models/TKU410410103__hubert-large-japanese-asr",
  "secondary_model_dir": "models/shrippen__kaiwa-kana-ctc",
  "extra_table": "",
  "table_path": ""
}
```

| 键 | 默认 | 说明 |
|---|---|---|
| `long_vowel_mode` | `"auto"` | `auto` 按整首歌哪种风格匹配行数更多自动选；`split` 每モーラ分写（`to u`）；`merge` 合并（`tou`）；`strip` 省略长音 |
| `particle_ha` | `"wa"` | 助词 `は` 的写法；改成 `"ha"` 则按假名写 |
| `particle_he` | `"e"` | 助词 `へ` 的写法；改成 `"he"` 则按假名写 |
| `decision_mode` | `"acoustic_gate"` | `acoustic_gate` 或 `always` |
| `acoustic_gate_abs` | `8.0` | 绝对 NLL 差阈值 |
| `acoustic_gate_per_mora` | `0.5` | 每モーラ NLL 差阈值 |
| `acoustic` | `true` | 是否启用声学校验 |
| `acoustic_ensemble` | `false` | 是否启用主模型 + 次模型集成 |
| `backup` | `true` | 写回前是否生成 `.bak` |
| `model_dir` | `models/TKU410410103__hubert-large-japanese-asr` | 主模型目录 |
| `secondary_model_dir` | `models/shrippen__kaiwa-kana-ctc` | 次模型目录；缺失时自动只用主模型 |
| `extra_table` | `""` | 额外多音字表 JSON |
| `table_path` | `""` | 假名映射表 CSV |

`config.py` 里的 `sokuon_marker`、`hatsuon`、`particle_wo`、`auto_fix_formatting`、
`lyric_field_preference` 目前是预留字段，尚未参与计算；促音固定输出 `'k ka`，撥音固定为
独立 `n`，`を` 固定 `wo`。

长音 `merge` 模式对动词、形容词、助动词词尾做了保护（如 `問う`、`でしょう`），不会误并。

## 假名映射表

全部有效映射在 **`config/kana2romaji.csv`**（UTF-8 CSV，四列 `kana,romaji,type,note`，
`#` 开头为注释）。改完直接重跑，无需重启。

```powershell
py src\romajilrc check-table
py src\romajilrc analyze --input "D:\Music"
```

优先级：

```
--table  >  环境变量 ROMAJI_TABLE  >  config/kana2romaji.csv  >  config/kana2romaji.default.csv
```

当前主表有 147 个可映射条目，已包含外来音（`ふぁ`、`てぃ`、`ゔ` 等），
与内置基线一致，`check-table` 不会提示缺失。`config/foreign.csv` 仅作为外来音行备份保留。

促音、撥音、长音、助词由规则处理，不在 CSV 里。

详见：

- [假名罗马音规则.md](config/假名罗马音规则.md)
- [如何修改映射表.md](config/如何修改映射表.md)

## 多音字候选表

内置候选在 `src/romajilrc/polyphones.py`：

| 表 | 条数 |
|---|---|
| 词形 `WORDS` | 322 |
| 单字 `KANJI` | 132 |
| 数字 `NUMERALS` | 14 |
| 词形备选读音 | 119 |
| 单字备选读音 | 155 |

词形按辞书形收录，分析时会尝试把活用語幹（如 `見惚れ` → `見惚れる`）折回去查。

表外新词用 `--extra-table` 增量补充，不必改代码：

```json
{"words": {"故郷": ["コキョウ", "フルサト"]}, "kanji": {"賭": ["カ", "ト"]}}
```

```powershell
py src\romajilrc analyze --input 目录 --extra-table my.json
```

示例见 [extra_table.example.json](config/extra_table.example.json)。

## 项目结构

```
RomajiCorrect/                        ← 工程根（本文件所在目录）
├─ src/                               代码
│  ├─ romajilrc/                      代码包
│  │  ├─ __main__.py                  CLI：scan/analyze/review/apply/run/full-scan/check-table
│  │  ├─ config.py                    配置 dataclass 与加载
│  │  ├─ audio_meta.py                歌词标签读写（mutagen）
│  │  ├─ lrc.py                       LRC 解析与逐行还原
│  │  ├─ romaji.py                    假名→罗马音、促音/撥音/长音/助词规则
│  │  ├─ table_tools.py               映射表校验与基线对比
│  │  ├─ polyphones.py                多音字候选表
│  │  ├─ analyze.py                   分析、冲突定位、声学 gate
│  │  ├─ acoustic.py                  CTC 打分与逐句识别
│  │  ├─ fullscan.py                  全曲扫描、罗马音生成与比对
│  │  ├─ review.py                    HTML 复核页 + 终端交互
│  │  └─ apply.py                     重建文本并写回
│  ├─ selftest.py                     回归自检
│  └─ bench.py                        分阶段耗时测量
├─ config/                            配置与说明
│  ├─ kana2romaji.csv                 ★ 实际生效的映射表
│  ├─ kana2romaji.default.csv         内置基线表（勿改）
│  ├─ foreign.csv                     外来音行备份（已合并进主表）
│  ├─ test_table.csv                  映射表测试样例
│  ├─ extra_table.example.json        额外多音字表示例
│  ├─ 假名罗马音规则.md
│  └─ 如何修改映射表.md
├─ models/                            声学模型（合计约 1.9 GB）
│  ├─ TKU410410103__hubert-large-japanese-asr/            ★ 默认（约 1.26 GB）
│  └─ shrippen__kaiwa-kana-ctc/       可选次模型（约 631 MB）
├─ work/                              第三方依赖
│  └─ pylibs/                         随工程附带的 Python 依赖（约 202 MB）
└─ README.md
```

## 自检

```powershell
cd RomajiCorrect
py src\selftest.py                    # 自动在工程根/上级目录找 *.flac
py src\selftest.py --sample 歌曲路径
py src\bench.py                       # 分阶段耗时；也可把歌曲路径作为参数
```

## 已知限制

- 声学模型在混音/演唱上仍不稳定；新模型主要减少「把正确读音误报成冲突」，
  等音节候选（わたし/あたし、そば/はた）仍不保证正确，必须人工听。复核页每条都带音频切片。
- 多音字候选只覆盖内置表；未收录的词会落到「无法解释」，可用 `--extra-table` 补充。
- `full-scan` 的识别结果受演唱混音影响；相似度低只说明「模型听到的不像」，不等于歌词一定错。
- 双模型集成只改善候选排序，不保证等音节候选一定正确；对结果有疑问时以复核页试听为准。
- 只处理「已有罗马音行」的歌词；只有日文 + 翻译、没有罗马音的文件会标为 `no_romaji`。
- 自定义映射表当前未包含外来音，外来语片假名不会被转写（见[假名映射表](#假名映射表)）。
- 写回只动歌词标签所在字段，音频流不变；`apply` 会整行重建受影响的行。
- `.wav` 没有通用歌词标签，不在支持范围。
- 终端交互依赖 `winsound` 播放切片，非 Windows 环境会静默跳过音频播放。

## 常见问题

**`ModuleNotFoundError: sudachipy`**

确认从工程根运行，且 `work/pylibs/` 存在。启动时 `__main__._bootstrap()` 会把
`work/pylibs` 加入 `sys.path`；也可以手动 `pip install sudachipy sudachidict_core`。

**`model dir not found` / 声学阶段报错**

加 `--no-acoustic`，或把 `model_dir` / `--model-dir` 指向实际模型目录。模型目录必须包含
`config.json`、`model.safetensors`、`vocab.json`、`processor_config.json` 或
`preprocessor_config.json`、`tokenizer_config.json` 等文件。

**`ffmpeg` 找不到**

把 ffmpeg 加入 `PATH`，或在能调用 `ffmpeg -version` 的终端里运行。

**`check-table` 提示与基线不一致**

当前主表已包含外来音，正常情况下应显示「缺失 0」。如果提示缺失，检查
`config/kana2romaji.csv` 是否被手动删减；`config/foreign.csv` 保留了外来音行备份。

**某首歌词出现「无法解释」**

多为词典读音与歌词差异无法用现有候选解释。用 `--extra-table` 补充该词读音，
或直接查看 `songs/<id>.json` 的 `unexplained` 字段。

**歌曲被标为 `no_romaji`**

该文件的歌词里没有拉丁字母行。常规 `analyze` 只修正已有罗马音；需要从音频生成罗马音时，
使用 `full-scan`。

**文件名含不间断空格（U+00A0）**

程序按文件系统路径处理，不解析文件名；命令行传参时注意引号即可。

## 相关文档与产物

- [假名罗马音规则.md](config/假名罗马音规则.md)：完整对照表与 R1–R7 规则。
- [如何修改映射表.md](config/如何修改映射表.md)：改表、校验、临时换表。
- [selftest.py](src/selftest.py)、[bench.py](src/bench.py)：自检与基准脚本。

同工作区下的 [JMRecognition](https://github.com/gzczy1024/JMRecognition) 负责外来语识别与翻译复核，
与本工具相互独立，可配合使用。
