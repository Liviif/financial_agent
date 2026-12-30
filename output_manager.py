import rubric
"""输出格式化：题目文件夹管理、表格收集、HTML 报告生成。
所有结果统一存放在 agent_results，每道题一个独立文件夹。
"""
import html
import json
import re
import string
from datetime import datetime
from pathlib import Path

import pandas as pd

from settings import OUTPUT_DIR, MODEL


# ---------- 题目文件夹管理 ----------

def _slug(text: str, maxlen: int = 24) -> str:
    """把题目压缩成合法且 URL 安全的文件夹名（保留中英文、数字、下划线、连字符）"""
    text = re.sub(r"^#{1,6}\s*", "", text)     # 去掉 md 一级标题的 # 前缀
    s = re.sub(r"[^\w-]+", "_", text).strip("_-")
    return s[:maxlen] or "task"


def new_task_dir(question: str) -> Path:
    """在结果根目录下创建本次题目的专属文件夹，如 20261215_143001_沪深300波动率分析"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{stamp}_{_slug(question)}"
    d, n = OUTPUT_DIR / base, 1
    while d.exists():
        d = OUTPUT_DIR / f"{base}_{n}"
        n += 1
    d.mkdir()
    return d


def _safe_relpath(filename: str) -> Path:
    """把浏览器传来的相对路径清洗成安全的子路径，防止目录穿越"""
    parts = [p for p in filename.replace("\\", "/").split("/")
             if p and p not in (".", "..") and ":" not in p]
    return Path(*parts) if parts else Path("unnamed_file")


def save_data_uploads(files, task_dir: Path) -> int:
    """把上传的数据（多选文件或整个文件夹）按相对路径存入 data/ 子文件夹，
    供分析代码遍历读取；返回成功保存的文件数"""
    n = 0
    for fs in files or []:
        if not fs or not fs.filename:
            continue
        rel = _safe_relpath(fs.filename)
        if rel.name.startswith(".") or rel.name.lower() == "desktop.ini":
            continue                      # 跳过隐藏文件
        dest = task_dir / "data" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        fs.save(dest)
        n += 1
    return n


# ---------- 元信息（供前端历史列表使用） ----------

def write_meta(task_dir: Path, question: str, status: str, error: str = "") -> None:
    meta = {"model": MODEL, "question": question,
            "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": status, "error": error}
    (task_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def read_meta(task_dir: Path) -> dict:
    f = task_dir / "meta.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {"question": task_dir.name, "created": "",
            "status": "done", "error": ""}


def list_tasks() -> list:
    """扫描结果根目录，返回历史题目（新的在前）"""
    tasks = []
    if OUTPUT_DIR.exists():
        for d in sorted(OUTPUT_DIR.iterdir(), reverse=True):
            if d.is_dir() and (d / "meta.json").exists():
                tasks.append({"id": d.name, **read_meta(d)})
    return tasks


# ---------- 报告组装 ----------

def _extract_metrics(run_log: str) -> dict:
    """从运行日志中提取代码打印的扁平 JSON 指标"""
    out = run_log.split("[stderr]")[0]
    for m in reversed(re.findall(r"\{[^{}]*\}", out)):
        try:
            data = json.loads(m)
            if data and all(isinstance(v, (int, float, str)) for v in data.values()):
                return data
        except json.JSONDecodeError:
            continue
    return {}


def _csv_to_section(csv_path: Path) -> str:
    """单个 CSV：预览表 + 完整文件下载链接"""
    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, encoding="gbk")
    tbl = df.to_html(index=False, max_rows=15, border=0, classes="tbl")
    return (f"<h3>{html.escape(csv_path.name)}（预览前 15 行）</h3>{tbl}"
            f'<p><a href="{csv_path.name}" download>下载完整表格</a></p>')


_REPORT = string.Template("""\
<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>$title - 金融分析报告</title>
<style>
  :root { --primary:#1a3a5c; --accent:#c8a24b; --bg:#f6f7f9; }
  * { box-sizing:border-box; }
  body { font-family:"Microsoft YaHei",sans-serif; margin:0; background:#f6f7f9; color:#222; }
  header { background:#1a3a5c; color:#fff; padding:28px 40px; }
  header h1 { margin:0 0 6px; font-size:22px; }
  header .sub { color:#c8d4e2; font-size:13px; }
  main { max-width:960px; margin:24px auto; padding:0 20px; }
  section { background:#fff; border-radius:8px; padding:24px 28px; margin-bottom:20px;
            box-shadow:0 1px 4px rgba(0,0,0,.08); }
  h2 { font-size:17px; color:#1a3a5c; border-left:4px solid #c8a24b;
       padding-left:10px; margin:0 0 14px; }
  h3 { font-size:15px; color:#444; margin:18px 0 8px; }
  pre { background:#f2f4f7; padding:12px; border-radius:6px; white-space:pre-wrap;
        font-size:13px; line-height:1.7; }
  table { border-collapse:collapse; width:100%; font-size:13px; }
  .tbl th, .metrics th, .tbl td, .metrics td { border:1px solid #dde3ea; padding:6px 10px; }
  .tbl th, .metrics th { background:#1a3a5c; color:#fff; text-align:left; }
  .tbl tr:nth-child(even), .metrics tr:nth-child(even) { background:#f6f8fa; }
  figure { margin:16px 0; text-align:center; }
  figure img { max-width:100%; border:1px solid #e2e6ea; border-radius:6px; }
  figcaption { color:#888; font-size:12px; margin-top:6px; }
  .score-big { font-size:26px; font-weight:bold; color:#1a3a5c; margin:4px 0; }
  .score-big small { font-size:14px; color:#888; font-weight:normal; }
  footer { text-align:center; color:#999; font-size:12px; padding:16px; }
</style>
</head>
<body>
<header>
  <h1>$question</h1>
  <div class="sub">金融分析报告 · 生成时间：$generated</div>
</header>
<main>
  <section><h2>关键指标</h2>$metrics</section>
  $grade
  <section><h2>分析方案</h2><pre>$plan</pre></section>
  <section><h2>解题报告</h2>$report</section>
  <section><h2>可视化图表</h2>$charts</section>
  <section><h2>数据表格</h2>$tables</section>
</main>
<footer>由金融分析 Agent 自动生成</footer>
</body>
</html>
""")


def usage_summary(folders):
    counts = []
    for folder in folders:
        path = folder / "usage.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf8").splitlines():
                try:
                    counts.append((json.loads(line).get("usage") or {}).get("total_tokens"))
                except (ValueError, AttributeError):
                    counts.append(None)
    if not counts:
        return ""
    known = [n for n in counts if type(n) is int]
    total = f"{sum(known):,} tokens" if known else "用量未知"
    return f"<p>模型返回 {len(counts)} 次，已知用量合计 {total}（{len(known)} 次提供用量）</p>"


def render_report(task_dir: Path, question: str, ctx: dict, grade: dict = None) -> Path:
    """把链式各步结果组装成 report.html，图表/表格用相对路径引用同目录文件。
    grade 为阅卷结果（可选），存在时报告顶部展示评分与扣分点"""
    charts = "".join(
        f'<figure><img src="{p.name}" alt="{html.escape(p.name)}">'
        f"<figcaption>{html.escape(p.name)}</figcaption></figure>"
        for p in sorted(task_dir.glob("*.png"))
    ) or "<p>本次未生成图表</p>"

    tables = "".join(_csv_to_section(p) for p in sorted(task_dir.glob("*.csv"))) \
        or "<p>本次未生成表格</p>"

    metrics = ctx["metrics"]
    if metrics:
        rows = "".join(
            f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>"
            for k, v in metrics.items())
        metrics_html = f'<table class="metrics">{rows}</table>'
    else:
        metrics_html = "<p>未提取到关键指标，详见运行日志（run_log.txt）</p>"

    grade_section = ""
    if grade:
        score = grade.get("score")
        shown = "未评出" if score is None else f"{score}<small> / 10</small>"
        ded = "".join(f"<li>{html.escape(str(d))}</li>"
                      for d in grade.get("deductions", []))
        grade_section = (
            f'<section><h2>评分（对照参考答案）</h2>'
            f'<p class="score-big">{shown}</p>'
            f'<p>{html.escape(str(grade.get("rationale", "")))}</p>'
            + rubric.panel(grade,question)
            + "</section>")

    plan = html.escape(ctx.get("plan", ""))
    page = _REPORT.safe_substitute(
        title=html.escape(question), question=html.escape(question),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        metrics=metrics_html, grade=usage_summary([task_dir]) + grade_section, plan=plan,
        report=ctx.get("report", ""), charts=charts, tables=tables)

    out = task_dir / "report.html"
    out.write_text(page, encoding="utf-8")
    return out
