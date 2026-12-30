"""批量模式：把多题题库（### Qxx 标题分隔）拆分为逐题任务，
在后台线程中逐题执行链式流程，进度实时写入 batch_meta.json，
完成后生成 batch.html 汇总页（Q1、Q2…逐题解题总结）。
"""
import json
import html
import hashlib
import rubric
import re
import string
import traceback
from datetime import datetime
from pathlib import Path

from settings import MODEL
from chain import placeholder, ServiceUnavailable, inventory, solve, grade_solution
from output_manager import _slug, render_report, usage_summary

# 匹配 ### Q01　标题（★） 形式的题目标题（## ~ #### 均可）
Q_HEAD = re.compile(r"^#{2,4}[^\S\r\n]*(Q\d{1,3})(?!\d)[^\S\r\n]*(.*)$", re.M | re.I)


def parse_questions(md_text: str):
    """按 Qxx 标题拆分题库。返回 (前言（通用约定等）, [ {qid, title, body} ])"""
    heads = list(Q_HEAD.finditer(md_text))
    if not heads:
        return "", []
    # 只继承章节说明，不跨题复制解答、题干或参考答案。
    section = re.compile(r"^##[ \t]+((?:[一二三四五六七八九十\d]+[、.．]|第\S+章|[^\n]*组共用).*)$", re.M)
    intro = md_text[:heads[0].start()].strip()
    preamble, shared = intro, ""
    sections = list(section.finditer(intro))
    if sections and re.match(r"[一二三四五六七八九十\d]+[、.．]", sections[-1][1].strip()):
        preamble = intro[:sections[-1].start()].strip()
        shared = intro[sections[-1].end():].strip()
    complete = ""
    questions = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(md_text)
        body = md_text[m.end():end].strip()
        boundary = section.search(body) if i+1 < len(heads) else None
        number = int(m[1][1:])
        span = re.search(r"(?:以下|适用|第)\s*Q?(\d+)\s*[-—–~至]\s*Q?(\d+)\s*题", shared, re.I)
        use = shared and (not span or int(span[1]) <= number <= int(span[2]))
        text = body[:boundary.start()].strip() if boundary else body
        text=re.sub(r"\n##[ \t]+(?:描述性统计|数据构造与指标|OLS 与面板模型|工具变量与 DID|PSM 与合成控制|盈余管理)\s*$","",text)
        sample = re.search(r"使用 ((?:`\w+`、?)+) 均非缺失的样本",text)
        if sample:
            complete=sample[1]
        elif complete and "使用上述完整样本" in text:
            text=text.replace("使用上述完整样本",f"使用 {complete} 均非缺失的样本")
        if use:
            text = f"【本组共用条件】{shared}\n【本题要求】{text}"
        questions.append(dict(qid=f"Q{number:02d}", title=m[2].strip(), body=text))
        if boundary:
            complete = ""
            shared = body[boundary.end():].strip()
    # 只继承题面明确给出的简单比例定义，不读取其他题的答案。
    defs={}
    for q in questions:
        for name,src,div in re.findall(r"构造\s*`([a-zA-Z_]\w*)\s*=\s*([a-zA-Z_]\w*)\s*/\s*([1-9]\d*)`",q["body"]):
            defs.setdefault(name,set()).add((src,div))
        for name,values in defs.items():
            if len(values)!=1 or not re.search(rf"\b{name}\b",q["body"]) or re.search(rf"\b{name}\s*=(?!\s*β)",q["body"]):
                continue
            src,div=next(iter(values))
            q["body"]=f"【变量定义】{name} = {src}/{div}\n"+q["body"]
    return preamble, questions


def _write_progress(batch_dir: Path, **kw) -> None:
    data = {"updated": datetime.now().strftime("%H:%M:%S")}
    data.update(kw)
    (batch_dir / "batch_meta.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_batch_meta(batch_dir: Path) -> dict:
    f = batch_dir / "batch_meta.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {"total": 0, "done": 0, "current": "", "items": [], "finished": False}


def _summarize(ctx: dict, maxlen: int = 180) -> str:
    """从报告 HTML 片段中提取「结论」部分的纯文本作为该题摘要"""
    text = re.sub(r"<[^>]+>", " ", ctx.get("report", ""))
    text = re.sub(r"\s+", " ", text).strip()
    m = re.search(r"结论[:：\s]*(.+)$", text)
    seg = m.group(1).strip() if m else text
    return seg[:maxlen] + ("…" if len(seg) > maxlen else "")


_BATCH = string.Template("""\
<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>$title - 批量解题汇总</title>
<style>
  :root { --primary:#1a3a5c; --accent:#c8a24b;
          --s10:#2e7d32; --s7:#66bb6a; --s4:#ffa726; --s0:#d32f2f; }
  * { box-sizing:border-box; }
  body { font-family:"Microsoft YaHei",sans-serif; margin:0; background:#f6f7f9; color:#222; }
  header { background:#1a3a5c; color:#fff; padding:28px 40px; }
  header h1 { margin:0 0 6px; font-size:22px; }
  header .sub { color:#c8d4e2; font-size:13px; }
  main { max-width:1080px; margin:24px auto; padding:0 20px; }

  /* ========== 顶部跑分仪表盘 ========== */
  .dashboard { display:grid; grid-template-columns:repeat(4, 1fr); gap:14px;
               margin-bottom:20px; }
  .kpi { background:#fff; border-radius:10px; padding:16px 18px;
         box-shadow:0 1px 4px rgba(0,0,0,.07); }
  .kpi .label { color:#708090; font-size:12px; margin-bottom:4px; }
  .kpi .val { font-size:26px; font-weight:bold; color:#1a3a5c; line-height:1.1; }
  .kpi .subval { color:#708090; font-size:11px; margin-top:4px; }
  .kpi.good .val { color:#2e7d32; }
  .kpi.warn .val { color:#e65100; }
  .kpi.bad .val  { color:#c62828; }

  .charts { display:grid; grid-template-columns:1fr; gap:18px;
            margin-bottom:20px; }
  .chart-card { min-width:0; background:#fff; border-radius:10px; padding:18px 20px;
                box-shadow:0 1px 4px rgba(0,0,0,.07); }
  .chart-card h4 { margin:0 0 12px; font-size:14px; color:#1a3a5c;
                   border-left:3px solid var(--accent); padding-left:8px; }
  svg { display:block; width:100%; height:auto; }
  .dist-bar rect { transition:opacity .2s; }
  .dist-bar rect:hover { opacity:.75; }
  .legend { display:flex; gap:10px; flex-wrap:wrap; margin-top:8px;
            font-size:12px; color:#555; }
  .legend span { display:inline-flex; align-items:center; gap:4px; }
  .legend .sw { display:inline-block; width:12px; height:12px;
                border-radius:3px; }

  @media (max-width:820px) {
    .dashboard { grid-template-columns:repeat(2, 1fr); }
    .charts    { grid-template-columns:1fr; }
  }

  /* ========== 每题卡片（保持原样） ========== */
  .card { background:#fff; border-radius:8px; padding:20px 24px; margin-bottom:18px;
          box-shadow:0 1px 4px rgba(0,0,0,.08); }
  .qhead { display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
  .qtag { background:var(--accent); color:#fff; border-radius:6px;
          padding:3px 10px; font-weight:bold; font-size:14px; flex-shrink:0; }
  .qhead h3 { margin:0; font-size:16px; color:var(--primary); flex:1; }
  .badge { padding:2px 10px; border-radius:10px; font-size:12px; }
  .badge.done { background:#e3f4e6; color:#2e7d32; }
  .badge.error { background:#fdeaea; color:#c62828; }
  .badge.running { background:#e8eefc; color:#3949ab; }
  .score { padding:2px 12px; border-radius:10px; font-size:14px; font-weight:bold; }
  .s10 { background:#2e7d32; color:#fff; }
  .s7  { background:#e3f4e6; color:#2e7d32; }
  .s4  { background:#fff3e0; color:#e65100; }
  .s0  { background:#fdeaea; color:#c62828; }
  .snone { background:#eceff1; color:#78909c; }
  .summary { color:#445; font-size:13px; line-height:1.8; margin:12px 0 6px; }
  .rationale { color:#667; font-size:12px; line-height:1.7; margin:6px 0; }
  table { border-collapse:collapse; width:100%; font-size:13px; margin-top:10px; }
  .card {overflow-wrap:anywhere} .metrics th, .metrics td { border:1px solid #dde3ea; padding:5px 10px; }
  .metrics th { background:#f0f3f7; color:#1a3a5c; text-align:left; width:40%; }
  a { color:var(--primary); }
  footer { text-align:center; color:#999; font-size:12px; padding:16px; }
</style>
</head>
<body>
<header>
  <h1>$title</h1>
  <div class="sub">批量解题汇总（10 分制）· 生成时间：$generated</div>
</header>
<main>

$dashboard_html

$chart_html

$cards

</main>
<footer>由金融分析 Agent 自动生成 · 解题完成后才对照参考答案独立阅卷 · 点击链接查看完整报告与图表</footer>
</body>
</html>
""")


# ---------- 跑分仪表盘 & 图表 ----------

def _build_dashboard(scores, total, ok, err):
    """四个 KPI 卡片：总分/平均分/中位数/准确率（≥7 视为"合格"）"""
    import statistics as _s
    if not scores:
        return f"<p>已作答 {ok}/{total} · 失败 {err} · 待续跑 {total-ok-err} · 已评分 0</p>"
    total_score = sum(scores)
    max_possible = len(scores) * 10
    avg = total_score / len(scores)
    med = _s.median(scores)
    pass_rate = sum(1 for s in scores if s >= 7) / len(scores) * 100
    acc_rate = sum(1 for s in scores if s >= 4) / len(scores) * 100   # ≥4 视为"有效完成"
    good = "good" if pass_rate >= 60 else "warn" if pass_rate >= 30 else "bad"
    style = {"good": "good", "warn": "warn", "bad": "bad"}[good]

    kpis = [
        ("已评总分", f"{total_score}<small style='color:#999;font-size:14px'> / {max_possible}</small>",
         f"{len(scores)} / {total} 题有评分", ""),
        ("已评平均分", f"{avg:.2f}",
         f"中位数 {med}", style),
        ("≥4 分占比", f"{acc_rate:.1f}%",
         f"{sum(1 for s in scores if s>=4)} / {len(scores)} 题有效",
         "good" if acc_rate >= 70 else "warn" if acc_rate >= 40 else "bad"),
        ("优良率 (≥7分)", f"{pass_rate:.1f}%",
         f"{sum(1 for s in scores if s>=7)} / {len(scores)} 题优良", style),
    ]
    html_parts = ['<section class="dashboard">']
    for label, val, sub, cls in kpis:
        cls_attr = f' class="kpi {cls}"' if cls else ' class="kpi"'
        html_parts.append(
            f'<div{cls_attr}>'
            f'<div class="label">{label}</div>'
            f'<div class="val">{val}</div>'
            f'<div class="subval">{sub}</div></div>')
    html_parts.append('</section>')
    html_parts.append(f'<p>整卷 {total_score}/{total*10}（{total_score/(10*total):.1%}） · 评分覆盖率 {len(scores)/total:.1%} · 执行失败 {err} 题 · 未评分按 0 计入整卷</p>')
    return "\n".join(html_parts)


def score_groups(items):
    # 固定题号区间。缺失、失败题保留位置，真实零分计入均分。
    pairs = [(int(it["qid"][1:]), it.get("score")) for it in items]
    size = 5 if len(items) > 10 else 1
    groups = {}
    for number, score in pairs:
        start = (number-1)//size*size+1
        groups.setdefault(start, []).append((number, score))
    for start, rows in sorted(groups.items()):
        end = min(start+size-1, max(n for n,_ in pairs))
        label = f"Q{start:02d}" + (f"–Q{end:02d}" if end != start else "")
        valid = [v for _,v in rows if v is not None]
        yield label, sum(valid)/len(valid) if valid else None, len(valid), len(rows)


def _build_charts(items):
    scores = [it["score"] for it in items if it.get("score") is not None]
    """两个纯 SVG 图表：分数分布柱状图 + 按题号的分数折线/条形"""
    if not items or not scores:
        return ""
    # --- 分布 ---
    buckets = [("10", lambda s: s == 10, "#2e7d32"),
               ("7-9", lambda s: 7 <= s <= 9, "#66bb6a"),
               ("4-6", lambda s: 4 <= s <= 6, "#ffa726"),
               ("1-3", lambda s: 1 <= s <= 3, "#ef5350"),
               ("0",   lambda s: s == 0,     "#c62828")]
    counts = [(lbl, sum(1 for s in scores if fn(s)), c) for lbl, fn, c in buckets]
    max_count = max(c for _, c, _ in counts) or 1
    bar_w, chart_h = 70, 200
    gap, left, bottom = 22, 34, 24
    width = left + len(counts) * (bar_w + gap) + 10
    bars = []
    for i, (lbl, c, color) in enumerate(counts):
        h = int(c / max_count * (chart_h - 40)) + (4 if c else 0)
        x = left + i * (bar_w + gap)
        y = chart_h - bottom - h
        bars.append(
            f'<rect class="dist-bar" x="{x}" y="{y}" width="{bar_w}" height="{h}" fill="{color}" rx="3"/>'
            f'<text x="{x + bar_w/2}" y="{y - 6}" text-anchor="middle" font-size="12" fill="#333">{c}</text>'
            f'<text x="{x + bar_w/2}" y="{chart_h - bottom + 16}" text-anchor="middle" font-size="12" fill="#708090">{lbl}分</text>')

    chart1 = (
        f'<section class="chart-card">'
        f'<h4>分数分布</h4>'
        f'<svg style="max-width:620px;margin:auto" viewBox="0 0 {width} {chart_h}" preserveAspectRatio="xMidYMid meet">'
        f'<line x1="{left}" y1="{chart_h - bottom}" x2="{width-10}" y2="{chart_h - bottom}" stroke="#dde3ea"/>'
        f'<line x1="{left}" y1="0" x2="{left}" y2="{chart_h - bottom}" stroke="#dde3ea"/>'
        f'{"".join(bars)}'
        f'</svg>'
        f'<div class="legend">'
        f'<span><i class="sw" style="background:#2e7d32"></i>满分</span>'
        f'<span><i class="sw" style="background:#66bb6a"></i>优良</span>'
        f'<span><i class="sw" style="background:#ffa726"></i>及格</span>'
        f'<span><i class="sw" style="background:#ef5350"></i>较低</span>'
        f'<span><i class="sw" style="background:#c62828"></i>零分</span>'
        f'</div></section>')

    # --- 按题号条形（每 5 题聚合成一组，不挤） ---
    group_size = 5 if len(items) > 10 else 1
    avgs = list(score_groups(items))
    bw2, ch2, gap2, l2, b2 = 36, 224, 34, 10, 44
    w2 = l2 + len(avgs) * (bw2 + gap2) + 10
    bars2 = []
    for i, (lbl, value, count, total) in enumerate(avgs):
        display = "—" if value is None else f"{value:.1f}"
        v = value or 0
        h = int(v / 10 * (ch2 - 68))
        x = l2 + i * (bw2 + gap2)
        y = ch2 - b2 - h
        color = "#2e7d32" if v >= 7 else "#ffa726" if v >= 4 else "#c62828"
        bars2.append(
            f'<rect x="{x}" y="{y}" width="{bw2}" height="{h}" fill="{color}" rx="2"/>'
            f'<text x="{x + bw2/2}" y="{y - 4}" text-anchor="middle" font-size="11" fill="#333">{display}</text>'
            f'<text x="{x + bw2/2}" y="{ch2 - b2 + 14}" text-anchor="middle" font-size="10" fill="#708090">{lbl}</text>'
            f'<text x="{x+bw2/2}" y="{ch2-12}" text-anchor="middle" font-size="10" fill="#52677e">{count}/{total}</text>')

    chart2 = (
        f'<section class="chart-card">'
        f'<h4>逐题平均分（每 {group_size} 题一组）</h4>'
        f'<div style="overflow-x:auto"><svg style="display:block;width:100%;min-width:{w2}px" viewBox="0 0 {w2} {ch2}" preserveAspectRatio="xMidYMid meet">'
        f'<line x1="{l2}" y1="{ch2 - b2}" x2="{w2-10}" y2="{ch2 - b2}" stroke="#dde3ea"/>'
        f'{"".join(bars2)}'
        f'</svg></div><small>下方为已评分题数 / 组内题数。均分含零分，未评分不参与，整组未评显示 —。</small></section>')

    return f'<section class="charts">{chart1}{chart2}</section>'


def _score_chip(score) -> str:
    if score is None:
        return '<span class="score snone">未评分</span>'
    cls = ("s10" if score == 10 else "s7" if score >= 7
           else "s4" if score >= 4 else "s0")
    return f'<span class="score {cls}">{score} 分</span>'


def render_batch_report(batch_dir: Path, title: str, items: list) -> Path:
    """生成 batch.html：顶部跑分校准 + 图表，然后每题一张卡片"""
    cards = []
    for it in items:
        rows = "".join(
            f"<tr><th>{html_escape(str(k))}</th><td>{html_escape(str(v))}</td></tr>"
            for k, v in (it.get("metrics") or {}).items())
        metrics_html = f'<table class="metrics">{rows}</table>' if rows else ""
        badge = {"done": "完成", "error": "失败", "running": "进行中", "pending": "待续跑"}.get(
            it["status"], it["status"])
        rationale = (f'<p class="rationale">评分理由：{html_escape(it["rationale"])}</p>'
                     if it.get("rationale") else "")
        if it.get("points"):
            rationale += '<details><summary>展开评分规则与逐点依据</summary>'+rubric.panel(it)+'</details>'
        link = (f'<p><a href="{it["folder"]}/report.html">查看{html_escape(it["qid"])}完整报告 &rarr;</a></p>'
                if (batch_dir / it["folder"] / "report.html").is_file() else "")
        cards.append(
            f'<section class="card">\n'
            f'  <div class="qhead"><span class="qtag">{html_escape(it["qid"])}</span>\n'
            f'    <h3>{html_escape(it["title"])}</h3>\n'
            f'    {_score_chip(it.get("score"))}\n'
            f'    <span class="badge {it["status"]}">{badge}</span></div>\n'
            f'  {metrics_html}\n'
            f'  <p class="summary">{html_escape(it.get("summary", ""))}</p>\n'
            f'  {rationale}\n'
            f"  {link}\n"
            f'</section>')

    ok = sum(1 for i in items if i["status"] == "done")
    err = sum(1 for i in items if i["status"] == "error")
    scores = [i["score"] for i in items if i.get("score") is not None]

    dashboard_html = _build_dashboard(scores, len(items), ok, err)
    dashboard_html += usage_summary(batch_dir / it["folder"] for it in items)
    chart_html = _build_charts(items)

    page = _BATCH.safe_substitute(
        title=html_escape(title), generated=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        dashboard_html=dashboard_html, chart_html=chart_html,
        cards="\n".join(cards))
    out = batch_dir / "batch.html"
    out.write_text(page, encoding="utf-8")
    return out


def html_escape(s: str) -> str:
    import html as _h
    return _h.escape(s)


def saved_context(folder):
    path = folder / "answer.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        answer, metrics = data["answer"], data.get("metrics", {})
        if not isinstance(answer, str) or not answer.strip() or placeholder(answer) or not isinstance(metrics, dict):
            return None
        plan = folder / "plan.txt"
        return dict(answer=answer, metrics=metrics, folder=folder, code_ok=True,
                    plan=plan.read_text(encoding="utf8") if plan.exists() else "",
                    run_log=json.dumps(metrics, ensure_ascii=False),
                    report="<pre>" + html.escape(answer) + "</pre>")
    except (ValueError, KeyError, TypeError):
        return None


def below_full_score(items):
    return {it["qid"] for it in items if it.get("score") is not None and it["score"] < 10}


def solve_batch(batch_dir: Path, preamble: str, questions: list, title: str,
                answers: dict = None, prior=None) -> None:
    """后台线程入口：逐题执行链式流程，实时更新进度，最后生成汇总页。
    answers 为参考答案映射（qid -> 参考答案文本），只在解题完成后用于阅卷"""
    items = [{"qid": q["qid"], "title": q["title"],
              "folder": f"{q['qid']}_{_slug(q['title'], 20)}", "status": "pending"}
             for q in questions]
    paused = ""
    for it in items:
        ctx = saved_context(batch_dir / it["folder"])
        if ctx:
            it.update(status="done", summary=_summarize(ctx), metrics=ctx["metrics"])
    questions = list(questions)
    pairs = sorted(zip(items, questions), key=lambda pair: pair[0]["status"] != "done")
    try:
        catalog = inventory(batch_dir)
        ready = []
        for i, (it, q) in enumerate(pairs):
            it["status"] = "running"
            _write_progress(batch_dir, total=len(questions), done=i, current=it["qid"],
                            items=items, finished=False)
            q_dir = batch_dir / it["folder"]
            q_dir.mkdir(exist_ok=True)
            full_q = (f"【题库通用约定（对每道题都生效）】\n{preamble}\n\n"
                      f"【本题：{it['qid']}】\n标题：{q['title']}\n\n题目内容：\n{q['body']}")
            try:
                ctx = saved_context(q_dir) or solve(full_q, q_dir, workdir=batch_dir, manifest=catalog)   # cwd=batch_dir 以便读取 data/

                render_report(q_dir, full_q, ctx)
                if answers:
                    ready.append((it, full_q, q_dir, ctx))
                it["status"] = "done"
                it["summary"] = _summarize(ctx)
                it["metrics"] = ctx["metrics"]
            except ServiceUnavailable as e:
                it.update(status="pending", rationale=str(e))
                paused = str(e)
                break
            except Exception as e:
                traceback.print_exc()
                it["status"] = "error"
                it["score"] = None
                it["rationale"] = f"解答过程异常，未产生有效结果：{e}"
                it["summary"] = f"失败：{e}"
            _write_progress(batch_dir, total=len(questions), done=i + 1, current=it["qid"],
                            items=items, finished=False)
        for it, full_q, q_dir, ctx in (ready if not paused else []):
            _write_progress(batch_dir, total=len(items), done=len(items),
                            current="评分 " + it["qid"], items=items, finished=False)
            try:
                ref = answers.get(it["qid"])
                key = hashlib.sha256(json.dumps([rubric.VERSION,MODEL, full_q, ctx["answer"], ctx["metrics"], ref],
                                                sort_keys=True).encode()).hexdigest()
                grade_file = q_dir / "grade.json"
                grade = {}
                cached = prior / q_dir.name / "grade.json" if prior else grade_file
                if cached.exists():
                    try:
                        grade = json.loads(cached.read_text(encoding="utf8"))
                    except ValueError:
                        pass
                if grade.get("input_id") != key or grade.get("score") is None:
                    grade = grade_solution(full_q, ctx, ref, pause_on_error=True)
                    grade["input_id"] = key
                grade_file.write_text(json.dumps(grade, ensure_ascii=False), encoding="utf8")
                it.update(score=grade["score"], rationale=grade["rationale"], rubric_version=grade.get("version"),points=grade.get("points",[]))
                render_report(q_dir, full_q, ctx, grade)
            except ServiceUnavailable as e:
                paused = it["rationale"] = str(e)
                break
            except Exception:
                traceback.print_exc()
                it["rationale"] = "评分或报告更新失败"
    finally:
        try:
            render_batch_report(batch_dir, title, items)
        except Exception:
            traceback.print_exc()
        ok = sum(1 for it in items if it["status"] == "done")
        err = sum(1 for it in items if it["status"] == "error")
        _write_progress(batch_dir, total=len(questions), done=ok + err, current="",
                        items=items, finished=True, paused=paused)
        # 同步更新 meta.json：任务结束（批量页据此切换为结果展示，不再轮询）
        try:
            meta_file = batch_dir / "meta.json"
            meta = json.loads(meta_file.read_text(encoding="utf-8")) \
                if meta_file.exists() else {"question": title, "created": ""}
            meta["status"] = "paused" if paused else "done"
            meta["error"] = paused
            meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except Exception:
            traceback.print_exc()
