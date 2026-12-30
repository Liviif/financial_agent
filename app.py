"""入口默认启动桌面端。旧版 Flask 路由仅保留兼容。"""
import json
import re
import threading
import shutil
import traceback

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)

from settings import API_KEY, OUTPUT_DIR
from batch import below_full_score, parse_questions, read_batch_meta, solve_batch
from chain import grade_solution, solve
from output_manager import (list_tasks, new_task_dir, read_meta,
                            render_report, save_data_uploads, write_meta)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024   # 上传上限 200MB（文件夹场景）


def _get_question(req):
    """题目来源：优先文本框；为空则读取上传的 md/txt 题目文件。
    返回 (题目文本, 题目文件对象或 None)"""
    question = (req.form.get("question") or "").strip()
    qfile = req.files.get("questionfile")
    if qfile and qfile.filename and not question:
        raw = qfile.read()
        try:
            question = raw.decode("utf-8-sig").strip()
        except UnicodeDecodeError:
            question = raw.decode("gbk", errors="replace").strip()
        qfile.stream.seek(0)              # 回退指针，便于稍后存档
    return question, qfile


def _get_answers(req):
    """读取上传的参考答案文件（md/txt）。
    返回 (答案原文, 映射) ；映射为 {qid: 参考答案} 或 {"_raw": 全文}；未上传返回 (None, None)"""
    afile = req.files.get("answerfile")
    if not (afile and afile.filename):
        return None, None
    raw = afile.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gbk", errors="replace")
    afile.stream.seek(0)
    common, qs = parse_questions(text)
    if qs:
        mapping = {}
        for q in qs:
            key = q["qid"]
            content = q["body"] or q["title"]
            mapping[key] = "" if key in mapping or not content else (common + "\n" + content).strip()
    else:
        mapping = {"_raw": text}          # 答案文件无 Qxx 标题时按全文对照
    return text, mapping


@app.route("/")
def index():
    """首页：题目输入表单"""
    history = [t["id"] for t in list_tasks()
               if (OUTPUT_DIR / t["id"] / "batch_meta.json").is_file()]
    return render_template("index.html", history=history)


@app.post("/resume")
def resume():
    name = request.form.get("source", "")
    old = OUTPUT_DIR / name
    if not name or old.resolve().parent != OUTPUT_DIR.resolve() or not (old / "batch_meta.json").is_file():
        return "请先选择历史批次", 400
    question = read_meta(old)["question"]
    preamble, questions = parse_questions(question)
    if len(questions) < 2:
        return "原批次缺少完整题库", 400
    _, answers = _get_answers(request)
    chosen = request.form.get("redo", "").strip()
    redo = below_full_score(read_batch_meta(old)["items"]) if request.form.get("below_full") else set()
    if chosen:
        for token in re.split(r"[,，、\s]+", chosen):
            if not re.fullmatch(r"[Qq]?[0-9]{1,3}", token):
                return "题号格式示例：Q04,Q09,Q16", 400
            redo.add(f"Q{int(token.lstrip('Qq')):02d}")
        if redo - {q["qid"] for q in questions}:
            return "指定题号不在题库内", 400
    dest = new_task_dir(question)
    if (old / "data").is_dir():
        shutil.copytree(old / "data", dest / "data")
    (dest / "question.md").write_text(question, encoding="utf8")
    for folder in old.glob("Q[0-9]*_*"):
        if not folder.is_dir() or not (folder / "answer.json").is_file():
            continue
        if folder.name.split("_",1)[0] in redo:
            continue
        target = dest / folder.name
        target.mkdir()
        for f in folder.iterdir():
            if f.is_file() and (f.name in {"analysis.py","answer.json","plan.txt","run_log.txt"}
                                or f.suffix.lower() in (".png", ".csv")):
                shutil.copy2(f, target / f.name)
    write_meta(dest, question, status="running")
    threading.Thread(target=solve_batch, daemon=False,
                     args=(dest, preamble, questions, question.splitlines()[0][:60], answers),
                     kwargs={"prior": old}).start()
    return redirect(url_for("result", task_id=dest.name))


@app.errorhandler(404)
def not_found(e):
    """任何错误路径（如误输入 /index.html）自动跳回首页"""
    return redirect(url_for("index"))


@app.route("/run", methods=["POST"])
def run():
    """接收题目（文本框或 md 文件）与数据（多文件/文件夹），跑完链式流程后跳转结果页"""
    question, qfile = _get_question(request)
    if not question:
        return redirect(url_for("index"))

    task_dir = new_task_dir(question)
    task_id = task_dir.name
    if qfile and qfile.filename:
        qfile.save(task_dir / "question.md")   # 留档原始题目文件
    save_data_uploads(request.files.getlist("datafiles")
                      + request.files.getlist("datafolder"), task_dir)
    _, answers = _get_answers(request)   # 参考答案：只在解题完成后使用

    preamble, questions = parse_questions(question)
    if len({q["qid"] for q in questions}) != len(questions):
        return "题号重复，请检查题目文件", 400
    if len(questions) > 1:
        # 批量模式：题库含多题（### Qxx），后台线程逐题执行，页面轮询进度
        title = question.split("\n", 1)[0].strip()[:60] or "题库批量分析"
        write_meta(task_dir, question, status="running")
        threading.Thread(target=solve_batch, daemon=False,
                         args=(task_dir, preamble, questions, title,
                               answers)).start()
    else:
        try:
            ctx = solve(question, task_dir)
            grade = None
            if answers:                          # 解题完成后才阅卷
                if questions:
                    ref = answers.get(questions[0]["qid"], answers.get("_raw"))
                else:
                    ref = next(iter(answers.values())) if len(answers) == 1 else None
                grade = grade_solution(question, ctx, ref)
            render_report(task_dir, question, ctx, grade)
            write_meta(task_dir, question, status="done")
        except Exception as e:
            traceback.print_exc()
            write_meta(task_dir, question, status="error", error=str(e))
    return redirect(url_for("result", task_id=task_id))


@app.route("/result/<task_id>")
def result(task_id):
    """结果页：完成后内嵌展示报告，失败则展示错误信息"""
    d = OUTPUT_DIR / task_id
    if not d.is_dir():
        abort(404)
    return render_template("result.html", task_id=task_id, result_dir=str(d), meta=read_meta(d),
                           is_batch=(d / "batch_meta.json").exists())


@app.route("/progress/<task_id>")
def progress(task_id):
    """批量任务进度（前端每 5 秒轮询一次）。
    精简返回：不暴露所有题目列表，只给计数与当前题号。"""
    d = OUTPUT_DIR / task_id
    if not d.is_dir():
        abort(404)
    meta = read_batch_meta(d)
    # 过滤掉 items 全量（含每题 qid/title/rationale 等），
    # 只返回当前正在跑的那一题的简要信息，避免运行中前端拿到全部题目
    items = meta.pop("items", []) or []
    current_qid = None
    for it in items:
        if it.get("status") == "running":
            current_qid = it.get("qid")
            break
    meta["current_qid"] = current_qid
    return jsonify(meta)


@app.route("/files/<task_id>/<path:filename>")
def files(task_id, filename):
    """提供题目文件夹内文件（report.html、图表、CSV）的访问"""
    d = OUTPUT_DIR / task_id
    if not d.is_dir():
        abort(404)
    return send_from_directory(d, filename)


if __name__ == "__main__":
    from desktop import main
    main()
