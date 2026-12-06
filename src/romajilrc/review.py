# -*- coding: utf-8 -*-
"""HTML review pages and the interactive decision loop."""
import difflib
import html
import os
import re
import subprocess

from .romaji import kata2hira


def groups(rec):
    """One decision group per (surface, file_reading).

    Returns [(key, first_conflict, count, agg_scores)] where agg_scores sums the
    line-level NLL over every occurrence (more stable than a single line).
    """
    seen = {}
    for c in rec.get("conflicts", []):
        key = c.get("group") or "%s|%s" % (c["surface"], c["file_reading"])
        if key not in seen:
            seen[key] = [c, 0, {}]
        seen[key][1] += 1
        for rd, v in (c.get("scores") or {}).items():
            if v is None:
                continue
            agg = seen[key][2]
            agg[rd] = round(agg.get(rd, 0.0) + v, 2)
    return [(k, v[0], v[1], v[2]) for k, v in seen.items()]


def _ts(sec):
    """Seconds -> MM:SS.mmm"""
    sec = float(sec)
    mm = int(sec // 60)
    ss = sec - mm * 60
    return "%02d:%06.3f" % (mm, ss)


def _slice(audio_path, ts, dur, dst):
    if os.path.exists(dst):
        return dst
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-v", "error",
           "-ss", "%.3f" % max(0.0, ts - 0.2), "-t", "%.3f" % max(0.8, dur),
           "-i", audio_path, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", dst]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
    except Exception:
        return None
    return dst if os.path.exists(dst) and os.path.getsize(dst) > 1000 else None


def _next_ts(rec, ts):
    ts_all = sorted({c["ts"] for c in rec.get("conflicts", [])} |
                    {ch["ts"] for ch in rec.get("changes", [])} |
                    {u["ts"] for u in rec.get("unexplained", [])})
    nxt = [t for t in ts_all if t > ts]
    return min(10.0, (nxt[0] - ts) if nxt else 8.0)


def _tokens(s):
    return re.findall(r"\S+", s)


def _diff_rows(old, new):
    """Two vertically-aligned rows; differing cells are coloured."""
    o, n = _tokens(old), _tokens(new)
    sm = difflib.SequenceMatcher(a=o, b=n, autojunk=False)
    cols = []  # (top, top_cls, bot, bot_cls)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for t in o[i1:i2]:
                cols.append((t, "eq", t, "eq"))
        elif tag == "delete":
            for t in o[i1:i2]:
                cols.append((t, "del", "", ""))
        elif tag == "insert":
            for t in n[j1:j2]:
                cols.append(("", "", t, "ins"))
        else:  # replace
            a, b = o[i1:i2], n[j1:j2]
            for k in range(max(len(a), len(b))):
                ta = a[k] if k < len(a) else ""
                tb = b[k] if k < len(b) else ""
                cols.append((ta, "del" if ta else "", tb, "ins" if tb else ""))

    def cell(txt, cls):
        if not txt:
            return "<td class='diffblk'></td>"
        return "<td class='%s'><code>%s</code></td>" % (cls, html.escape(txt))

    top = "".join(cell(t, c) for t, c, _b, _bc in cols)
    bot = "".join(cell(t, c) for _t, _c, t, c in cols)
    return top, bot


_EDITOR_JS = """<script>
function saveCorrections(){
  var out={version:1,songs:{}};
  document.querySelectorAll('.editor').forEach(function(el){
    var sid=el.getAttribute('data-song'); if(!sid) return;
    if(!out.songs[sid]) out.songs[sid]={decisions:{},line_overrides:{}};
    var kind=el.getAttribute('data-kind');
    if(kind==='conflict'){
      var sel=el.querySelector('.decision');
      var custom=el.querySelector('.custom-reading');
      var val=sel ? sel.value : '';
      if(val==='__custom__') val=custom ? (custom.value||'').trim() : '';
      if(val) out.songs[sid].decisions[el.getAttribute('data-group')]=val;
    }else{
      var inp=el.querySelector('.line-text');
      var acc=el.querySelector('.accept');
      if(!inp || !acc || !acc.checked) return;
      var v=(inp.value||'').trim();
      if(v) out.songs[sid].line_overrides[el.getAttribute('data-line-idx')]=v;
    }
  });
  var blob=new Blob([JSON.stringify(out,null,1)],{type:'application/json'});
  var a=document.createElement('a');
  a.href=URL.createObjectURL(blob); a.download='romaji_review.json';
  document.body.appendChild(a); a.click(); a.remove();
  document.querySelectorAll('.save-status').forEach(function(s){
    s.textContent='已生成 romaji_review.json';
  });
}
document.querySelectorAll('.save-corrections').forEach(function(b){
  b.addEventListener('click',saveCorrections);
});
</script>"""


def render_song(rec, workdir, audio_path):
    out_dir = os.path.join(workdir, "review")
    sl_dir = os.path.join(out_dir, "slices", rec["id"])
    os.makedirs(sl_dir, exist_ok=True)

    esc = html.escape
    parts = ["<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>",
             "<title>%s — 复核</title>" % esc(rec["file"]),
             "<style>body{font-family:system-ui,'Microsoft YaHei',sans-serif;margin:24px;max-width:1100px}",
             "table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}",
             "th,td{border:1px solid #e2e2e2;padding:6px 8px;text-align:left;vertical-align:top}",
             "th{background:#f6f6f6}code{font-family:Consolas,monospace}",
             ".old{color:#b03030}.new{color:#106b28}.small{color:#666;font-size:12px}",
             ".card{border:1px solid #ddd;padding:10px;margin:10px 0;border-radius:6px}",
             "audio{height:26px;width:200px}",
             ".diffwrap{overflow-x:auto;margin-top:6px}",
             "table.diff{width:auto;border-collapse:collapse;font-size:13px}",
             "table.diff td{border:1px solid #eee;padding:2px 5px;white-space:nowrap}",
             ".del{background:#fdecea;color:#b03030}.ins{background:#e6f4ea;color:#106b28}",
             ".eq{color:#333}.diffblk{background:#fafafa;min-width:10px}",
             ".legend span{padding:0 6px}",
             ".editor{margin-top:8px;padding:8px;background:#fafafa;border:1px dashed #bbb;border-radius:4px}",
             ".editor select,.editor input{padding:4px;margin-right:6px;font-size:13px}",
             ".editor input.line-text{width:72%}",
             ".savebar{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ddd;z-index:2}",
             "button{padding:6px 10px;cursor:pointer}",
             "</style></head><body>"]
    parts.append("<p class='savebar'><button class='save-corrections'>保存校对 JSON</button> "
                 "<span class='save-status small'></span> "
                 "<span class='small'>选择候选项或编辑整行后保存，再用 "
                 "<code>apply --corrections romaji_review.json</code> 应用。</span></p>")
    parts.append("<h1>%s</h1>" % esc(rec["file"]))
    parts.append("<p class='small'>字段 <code>%s</code> · 时长 %.1fs · 长音风格 <b>%s</b> · "
                 "JP %d / RO %d / CN %d · 映射表 <code>%s</code></p>" % (
                     esc(str(rec.get("lyric_field", ""))), rec.get("duration", 0),
                     rec.get("mode", "?"), rec.get("counts", {}).get("JP", 0),
                     rec.get("counts", {}).get("RO", 0), rec.get("counts", {}).get("CN", 0),
                     esc("%s@%s" % ((rec.get("table") or {}).get("name", "?"),
                                    (rec.get("table") or {}).get("sha1", "?")))))

    parts.append("<h2>自动改动（%d 行）</h2>" % len(rec["changes"]))
    if rec["changes"]:
        parts.append("<table><tr><th>时间</th><th>日文</th><th>原文</th><th>修正</th><th>试听</th></tr>")
        for c in rec["changes"]:
            rel = "slices/%s/chg_%d.wav" % (rec["id"], int(c["ts"] * 10))
            ok = _slice(audio_path, c["ts"], _next_ts(rec, c["ts"]),
                        os.path.join(out_dir, rel))
            audio = ("<audio controls preload='none' src='%s'></audio>" % rel
                     if ok else "<span class='small'>音频不可用</span>")
            parts.append("<tr><td>%s</td><td>%s</td><td class='old'><code>%s</code></td>"
                         "<td class='new'><code>%s</code></td><td>%s</td></tr>"
                         % (_ts(c["ts"]), esc(c["jp"]), esc(c["old"]), esc(c["new"]), audio))
        parts.append("</table>")
    else:
        parts.append("<p class='small'>无。</p>")

    dec = rec.get("decisions", {})
    gs = groups(rec)
    parts.append("<h2>多音字待决（%d 组 / %d 行）</h2>" % (len(gs), len(rec["conflicts"])))
    for i, (key, c, count, agg) in enumerate(gs, 1):
        rel = "slices/%s/cf_%d.wav" % (rec["id"], int(c["ts"] * 10))
        ok = _slice(audio_path, c["ts"], _next_ts(rec, c["ts"]), os.path.join(out_dir, rel))
        audio = ("<audio controls preload='none' style='margin-left:12px' src='%s'></audio>"
                 % rel if ok else "<span class='small'>音频不可用</span>")
        chosen = dec.get(key)
        best_agg = min(agg.items(), key=lambda kv: kv[1])[0] if agg else None
        parts.append("<div class='card'>")
        parts.append("<b>%d. %s</b>（%s）· %d 处 · 例：<code>%s</code> %s" %
                     (i, esc(c["surface"]), esc(c["pos"]), count, _ts(c["ts"]), esc(c["jp"])))
        parts.append("<br><span class='small'>词典：%s　文件：%s</span>%s"
                     % (esc(kata2hira(c["dict_reading"])), esc(kata2hira(c["file_reading"])),
                        audio))
        parts.append("<table><tr><th>候选</th><th>整行罗马音</th><th>例 NLL</th>"
                     "<th>Σ NLL（%d 处）</th><th>状态</th></tr>" % count)
        for rd in c["options"]:
            nll = (c.get("scores") or {}).get(rd)
            tags = []
            if rd == c["file_reading"]:
                tags.append("文件")
            if rd == c["dict_reading"]:
                tags.append("词典")
            if best_agg == rd:
                tags.append("声学 Σ 最优")
            if chosen == rd:
                tags.append("选用")
            parts.append("<tr><td><code>%s</code></td><td><code>%s</code></td><td>%s</td>"
                         "<td>%s</td><td>%s</td></tr>"
                         % (esc(kata2hira(rd)),
                            esc((c.get("romaji_by_reading") or {}).get(rd, "")),
                            "—" if nll is None else "%.1f" % nll,
                            "—" if not agg else "%.1f" % agg.get(rd, 0.0),
                            esc(" / ".join(tags))))
        parts.append("</table>")
        opts = ["<option value=''>保持文件</option>"]
        for rd in c["options"]:
            sel = " selected" if chosen == rd else ""
            label = "%s (%s)" % (kata2hira(rd),
                                 (c.get("romaji_by_reading") or {}).get(rd, ""))
            opts.append("<option value='%s'%s>%s</option>"
                        % (esc(rd), sel, esc(label)))
        custom_sel = " selected" if chosen and chosen not in c["options"] else ""
        opts.append("<option value='__custom__'%s>自定义读音</option>" % custom_sel)
        custom_val = chosen if chosen and chosen not in c["options"] else ""
        parts.append("<div class='editor' data-kind='conflict' data-song='%s' data-group='%s'>"
                     "<label>校对：</label><select class='decision'>%s</select>"
                     "<input class='custom-reading' placeholder='自定义片假名读音' value='%s'>"
                     "<span class='small'>选择候选项，或输入片假名读音。</span></div>"
                     % (esc(rec["id"]), esc(key), "".join(opts), esc(custom_val)))
        parts.append("</div>")

    sup = rec.get("suppressed") or []
    if sup:
        parts.append("<h2>按音频采信歌词（%d 条，未改动）</h2>" % len(sup))
        parts.append("<p class='small'>这些位置词典读音与歌词不同，但音频与该处歌词罗马音"
                     "差异未超阈值，按「采信歌词」处理。</p>")
        parts.append("<table><tr><th>时间</th><th>词</th><th>词典</th><th>文件</th>"
                     "<th>NLL 差</th><th>每モーラ</th></tr>")
        for c in sup:
            g = c.get("gate") or {}
            parts.append("<tr><td>%s</td><td>%s</td><td><code>%s</code></td>"
                         "<td><code>%s</code></td><td>%s</td><td>%s</td></tr>"
                         % (_ts(c["ts"]), esc(c["surface"]), esc(kata2hira(c["dict_reading"])),
                            esc(kata2hira(c["file_reading"])),
                            "—" if not g else "%.1f" % g.get("gap", 0),
                            "—" if not g else "%.2f" % g.get("per_mora", 0)))
        parts.append("</table>")

    if rec.get("unexplained"):
        parts.append("<h2>无法解释的差异（%d）</h2>" % len(rec["unexplained"]))
        parts.append("<p class='small legend'>上=原文，下=规则生成　"
                     "<span class='del'>红</span>=原文多出/被替换　"
                     "<span class='ins'>绿</span>=规则生成多出　"
                     "<span class='diffblk'>灰</span>=无差异</p>")
        for u in rec["unexplained"]:
            rel = "slices/%s/un_%d.wav" % (rec["id"], int(u["ts"] * 10))
            ok = _slice(audio_path, u["ts"], _next_ts(rec, u["ts"]), os.path.join(out_dir, rel))
            audio = ("<audio controls preload='none' style='margin-left:12px' src='%s'></audio>"
                     % rel if ok else "<span class='small'>音频不可用</span>")
            top, bot = _diff_rows(u["old"], u["generated"])
            parts.append("<div class='card'>")
            parts.append("<b>%s</b> %s %s" % (_ts(u["ts"]), esc(u["jp"]), audio))
            if u.get("reason"):
                parts.append(" <span class='small'>（%s）</span>" % esc(u["reason"]))
            parts.append("<div class='diffwrap'><table class='diff'>"
                         "<tr>%s</tr><tr>%s</tr></table></div>"
                         % (top, bot))
            if u.get("acoustic_scores"):
                sc = u["acoustic_scores"]
                best = "文件" if u.get("acoustic_best") == "file" else "词典生成"
                parts.append("<p class='small'>声学相似度：文件 <b>%.3f</b> / 词典生成 "
                             "<b>%.3f</b> · 更接近：<b>%s</b>（识别：%s）</p>"
                             % (sc.get("file", 0), sc.get("generated", 0),
                                best, esc(u.get("asr_romaji", ""))))
            override = (rec.get("line_overrides") or {}).get(str(u["line_idx"]))
            value = override or u["generated"]
            checked = " checked" if override else ""
            parts.append(
                "<div class='editor' data-kind='unexplained' data-song='%s' data-line-idx='%s'>"
                "<label>建议整行罗马音：</label>"
                "<input class='line-text' value='%s'>"
                "<label><input type='checkbox' class='accept'%s> 采纳</label>"
                "<span class='small'>只有勾选「采纳」才会写回；不勾选保留原 LRC 行。</span></div>"
                % (esc(rec["id"]), esc(str(u["line_idx"])), esc(value), checked))
            parts.append("</div>")

    parts.append(_EDITOR_JS)
    parts.append("</body></html>")
    path = os.path.join(out_dir, "%s.html" % rec["id"])
    open(path, "w", encoding="utf-8").write("\n".join(parts))
    return path


def render_all(recs, workdir):
    """把每首歌的复核页合并成一份总校对页。"""
    out_dir = os.path.join(workdir, "review")
    os.makedirs(out_dir, exist_ok=True)
    esc = html.escape
    pages = []
    style = ""
    for r in recs:
        path = render_song(r, workdir, r["path"])
        txt = open(path, encoding="utf-8").read()
        if not style:
            m = re.search(r"<style>(.*?)</style>", txt, re.S)
            style = m.group(1) if m else ""
        m = re.search(r"<body>(.*?)</body>", txt, re.S)
        body = m.group(1) if m else ""
        body = re.sub(r"<script>.*?</script>", "", body, flags=re.S)
        # 单曲页的保存栏和一级标题在总页里由顶层统一提供
        body = re.sub(r"<p class='savebar'>.*?</p>", "", body, flags=re.S)
        body = body.replace("<h1>", "<h2>").replace("</h1>", "</h2>")
        pages.append((r, body))

    nav = " · ".join("<a href='#song_%s'>%s</a>"
                     % (esc(r["id"]), esc(r.get("rel") or r["file"]))
                     for r, _ in pages)
    parts = ["<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>",
             "<title>总校对（%d 首）</title>" % len(pages),
             "<style>%s</style></head><body>" % style,
             "<p class='savebar'><button class='save-corrections'>保存全部校对 JSON</button> "
             "<span class='save-status small'></span> "
             "<span class='small'>保存后用 <code>apply --corrections romaji_review.json</code> 应用。</span></p>",
             "<h1>总校对（%d 首）</h1><p class='small'>%s</p>" % (len(pages), nav)]
    for r, body in pages:
        parts.append("<section id='song_%s'><hr>%s</section>" % (esc(r["id"]), body))
    parts.append(_EDITOR_JS)
    parts.append("</body></html>")
    path = os.path.join(out_dir, "all.html")
    open(path, "w", encoding="utf-8").write("\n".join(parts))
    return path


def _play(wav):
    try:
        import winsound
        winsound.PlaySound(wav, winsound.SND_FILENAME)
    except Exception:
        pass


def run_interactive(recs, workdir):
    total = 0
    for rec in recs:
        gs = groups(rec)
        if not gs:
            continue
        print("\n=== %s ===" % rec["file"])
        for key, c, count, agg in gs:
            if rec.get("decisions", {}).get(key):
                continue
            wav = _slice(rec["path"], c["ts"], _next_ts(rec, c["ts"]),
                         os.path.join(workdir, "review", "slices", rec["id"],
                                      "cf_%d.wav" % int(c["ts"] * 10)))
            best_agg = min(agg.items(), key=lambda kv: kv[1])[0] if agg else None
            while True:
                print("\n%s（%s）· %d 处 · 词典=%s 文件=%s" %
                      (c["surface"], c["pos"], count,
                       kata2hira(c["dict_reading"]), kata2hira(c["file_reading"])))
                print("   例：%s" % c["jp"])
                for i, rd in enumerate(c["options"], 1):
                    nll = (c.get("scores") or {}).get(rd)
                    tag = "[文件]" if rd == c["file_reading"] else ""
                    extra = "" if nll is None else " nll=%.1f" % nll
                    sigma = "" if not agg else "  Σ=%.1f" % agg.get(rd, 0.0)
                    star = " ★" if best_agg == rd else ""
                    print("   %d) %-8s%s%s %s%s" % (i, kata2hira(rd), extra, sigma, tag, star))
                ans = input("   [1-%d]/Enter=保持文件/p=播放/s=跳过: " % len(c["options"])).strip().lower()
                if ans == "p":
                    if wav:
                        _play(wav)
                    else:
                        print("   （该行音频不可用）")
                    continue
                if ans == "s":
                    break
                if ans == "":
                    rec["decisions"][key] = None
                    break
                if ans.isdigit() and 1 <= int(ans) <= len(c["options"]):
                    rec["decisions"][key] = c["options"][int(ans) - 1]
                    total += 1
                    break
    return total
