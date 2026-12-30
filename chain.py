import rubric
"""生成解题脚本，验证实际输出，再独立阅卷。"""
import html
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path

from settings import API_KEY, BASE_URL, MODEL, CODE_TIMEOUT
from prompts import SOLVE, GRADE, STEP_GRADE, method_hint


class ServiceUnavailable(RuntimeError):
    """接口不可用时暂停本批，保留可恢复的结果。"""


class IncompleteOutput(ValueError):
    pass


def model_options():
    opts = {}
    if MODEL.lower() == "glm-5.4":
        return {"extra_body": {"reasoning_effort": "low"}}
    if MODEL.lower() == "glm-4.6" and "open.bigmodel.cn/" in BASE_URL:
        opts["extra_body"] = {"thinking": {"type": "disabled"}}
    return opts


def api_detail(exc):
    """只展示错误字段，不转储请求头、请求正文、鉴权信息。"""
    body=getattr(exc,"body",None)
    if not isinstance(body,dict):
        body={}
    error=body.get("error",body)
    if not isinstance(error,dict):
        error={"message":error}
    code=error.get("code") or body.get("code") or getattr(exc,"code",None) or "未提供"
    msg=error.get("message") or body.get("message") or error.get("detail")
    if not isinstance(msg,str):
        msg="未收到结构化错误消息，请核对 FINANCE_BASE_URL 是否为兼容接口根地址"
    text=f"HTTP {getattr(exc,'status_code',None) or '连接失败'} · {MODEL} · 业务码 {code} | {msg}"
    if API_KEY:
        text=text.replace(API_KEY,'[已隐藏]')
    return re.sub(r'(?i)(bearer\s+|(?:api[_-]?key|token)\s*[:=]\s*)\S+',r'\1[已隐藏]',text)[:500]


def request_chat(client,messages,limit):
    from openai import BadRequestError
    opts=model_options()
    def send():
        return client.chat.completions.create(model=MODEL,messages=messages,max_tokens=limit,**opts)
    try:
        return send()
    except BadRequestError as exc:
        # 仅对明确拒绝可选字段的 400 尝试一次兼容调用。
        if "thinking" not in opts.get("extra_body",{}) or "thinking" not in api_detail(exc).lower():
            raise
        opts.pop("extra_body")
        return send()


def llm(system, prompt, folder, stage):
    if not API_KEY:
        raise ServiceUnavailable("请配置 ZHIPU_API_KEY")
    from openai import OpenAI, APIConnectionError, APIStatusError
    limit = {"grade": 1200, "solve": 4096, "repair": 6144}[stage]
    if MODEL.lower()=="glm-5.4":
        limit += 2048  # 预留推理空间，按实际使用记录。
    try:
        with OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=180, max_retries=2) as client:
            response = request_chat(client,[
                {"role":"system","content":system},{"role":"user","content":prompt}],limit)
    except (APIConnectionError, APIStatusError) as exc:
        status = getattr(exc, "status_code", None)
        cause = type(exc.__cause__).__name__ if exc.__cause__ else ""
        detail = f"{stage} {type(exc).__name__} {status or ''} {cause}"
        with (folder / "api_errors.log").open("a", encoding="utf8") as log:
            print(datetime.now().isoformat(), detail, file=log)
        if status == 400:
            raise ServiceUnavailable(api_detail(exc)) from exc
        if status in (413, 422):
            raise RuntimeError(detail) from exc
        raise ServiceUnavailable(detail + "，请检查接口连接、密钥和额度后续跑") from exc
    choice = response.choices[0] if response.choices else None
    content = (choice.message.content or "").strip() if choice else ""
    finish = choice.finish_reason if choice else None
    usage = response.usage.model_dump() if response.usage else None
    with (folder / "usage.jsonl").open("a", encoding="utf8") as f:
        print(json.dumps(dict(stage=stage, model=MODEL, usage=usage, finish=finish,
                              limit=limit, chars=len(content))), file=f)
    if finish == "length" or not content.strip("# `~\n\t"):
        raise IncompleteOutput(f"{stage} 输出截断或为空，结束原因 {finish}，正文 {len(content)} 字符")
    return content


def inventory(root):
    import pandas as pd
    lines = []
    for file in sorted((root / "data").rglob("*")):
        if not file.is_file():
            continue
        info = file.relative_to(root).as_posix()
        try:
            ext = file.suffix.lower()
            if ext == ".csv":
                for enc in ("utf-8-sig", "gb18030"):
                    try:
                        cols = pd.read_csv(file, nrows=0, encoding=enc).columns
                        info += f" {enc} {list(cols[:24])}"
                        break
                    except UnicodeDecodeError:
                        continue
            elif ext in (".xls", ".xlsx"):
                with pd.ExcelFile(file) as book:
                    for name in book.sheet_names[:4]:
                        info += f" {name} {list(book.parse(name,nrows=0).columns[:18])}"
        except Exception:
            info += "（表头读取失败）"
        lines.append(info[:500])
        if len(lines) >= 200:
            lines.append("清单可能省略文件，请按需遍历")
            break
    return "\n".join(lines) or "无数据文件"


# Generated scripts may compute answer without printing it. Keep the fallback
# separate from stdout so an explicit result takes precedence.
RUN_SCRIPT = """
import json, runpy, sys
from pathlib import Path
script, fallback, tools_dir = sys.argv[1:]
sys.path.insert(0, tools_dir)
sys.argv = [script]
ns = runpy.run_path(script, run_name="__main__")
if "answer" in ns:
    try:
        data = dict(answer=ns["answer"], metrics=ns.get("metrics", {}))
        Path(fallback).write_text(json.dumps(data, allow_nan=False), encoding="utf8")
    except (ValueError, TypeError, OSError):
        pass
"""


def placeholder(answer):
    return isinstance(answer,str) and bool(re.fullmatch(
        r'(?:正在)?(?:检查|分析|计算|处理|读取|加载|调试|运行)(?:数据|文件|结果)?中?[。.！… ]*|(?:请稍候|待计算|待补充|TODO)[。.！… ]*',
        answer.strip(),re.I))


def parse_result(stdout, fallback):
    """只接受显式答案字段，避免把进度、日志或指标误当作答案。"""
    keys = ("answer", "final_answer", "答案", "最终答案")
    decoder = json.JSONDecoder()
    text = stdout.lstrip("\ufeff").strip()
    result = None
    fields = []
    pos = 0
    while pos < len(text):
        try:
            obj, pos = decoder.raw_decode(text, pos)
        except ValueError:
            pos = text.find("\n", pos)
            if pos < 0:
                break
        else:
            if isinstance(obj, dict):
                fields = list(obj)[:8]
                if any(key in obj for key in keys):
                    result = obj
        while pos < len(text) and text[pos].isspace():
            pos += 1
    if result is None and fallback.is_file():
        result = json.loads(fallback.read_text(encoding="utf8"))
    if result is None:
        if fields:
            why = "JSON 缺少 answer，收到字段 " + str(fields)[:160]
        else:
            why = "没有标准输出" if not text else "未找到含 answer 的 JSON 对象"
        raise ValueError(why + "。请在主流程实际调用计算函数并打印含 answer 的 JSON。")
    answer = next(result[k] for k in keys if k in result)
    if type(answer) is int or (type(answer) is float and math.isfinite(answer)):
        answer = str(answer)
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError(f"answer 为空或类型无效（{type(answer).__name__}），请返回非空答案字符串")
    if placeholder(answer):
        raise ValueError("仅返回进度占位符，请完成实际计算并返回最终答案")
    metrics = {}
    def collect(obj, prefix="", depth=0):
        if depth>6 or not isinstance(obj,dict):
            raise ValueError("metrics 应为字典，嵌套不超过6层")
        for key, value in obj.items():
            name = prefix + key
            if isinstance(value,dict):
                collect(value, name+".", depth+1)
            elif name in metrics or not (type(value) in (int,str) or
                         (type(value) is float and math.isfinite(value))):
                raise ValueError("metrics 中出现重名或无效值")
            else:
                metrics[name] = value
    collect(result.get("metrics",{}))
    return answer.strip(), metrics


def execute(code, root, folder, question=""):
    script = folder / "analysis.py"
    script.write_text(code, encoding="utf8")
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG"}}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        env.update(OUT_DIR=tmp, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", MPLBACKEND="Agg")
        fallback = Path(tmp) / "_answer.json"
        p = subprocess.run([sys.executable, "-c", RUN_SCRIPT, str(script), str(fallback), str(Path(__file__).resolve().parent)],
                           cwd=root, env=env,
                           capture_output=True, encoding="utf8", errors="replace",
                           timeout=CODE_TIMEOUT)
        with (folder / "run_log.txt").open("a", encoding="utf8") as f:
            print(p.stdout, p.stderr, sep="\n[stderr]\n", file=f)
        if p.returncode:
            raise ValueError(p.stderr[-900:] or "运行失败")
        answer, metrics = parse_result(p.stdout, fallback)
        if not metrics and re.search(r"信息不足|未找到.{0,80}文件|无法计算|缺少数据", answer):
            raise ValueError("未得出结果，请重新检查文件实际路径、字段和索引。原输出：" + answer[:180])
        target = re.search(r"最终有效样本.{0,10}N\s*=\s*([0-9,]+)", question)
        actual = re.search(r"总有效样本量\s*N\s*=\s*([0-9,]+)", answer)
        if target and actual and target[1].replace(",", "") != actual[1].replace(",", ""):
            raise ValueError("总有效样本量与题设不符，请核查删行与滞后顺序，不得硬填样本量")
        for path in Path(tmp).iterdir():
            if path.is_file() and path.suffix.lower() in (".png", ".csv") and not path.is_symlink():
                path.replace(folder / path.name)
        return answer, metrics


FENCE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})[ \t]*(python3?|py|python3\.\d+)?[ \t]*$", re.I | re.M)


def normalize_script(code, root):
    """仅处理已知参数拼写、明确的取模语法和唯一匹配的相对 CSV 路径。"""
    code = re.sub(r"(?m)^(\s*\w+\s*=\s*)(\w+\[['\"]\w+['\"]\])\s*%\s*(\d+)\s*isin\(",
                  r"\1\2.mod(\3).isin(",code)
    code = re.sub(r"(\bsm\.add_constant\([^\n]*?\b)hasconstant\s*=",r"\1has_constant=",code)
    def resolve(m):
        name=m[2]
        if (root/"data"/name).exists():
            return m[0]
        paths=[p for p in (root/"data").rglob("*.csv") if p.name==name and p.is_file()]
        if len(paths)!=1:
            return m[0]
        return m[1]+repr(paths[0].relative_to(root).as_posix())
    return re.sub(r"""(\bpd\.read_csv\(\s*)['"]data/([\w .-]+\.csv)['"]""",resolve,code)


def extract_code(raw):
    """优先保留合法源码，容忍未闭合、重复和带语言标记的围栏。"""
    raw = raw.replace("\r\n", "\n").strip().lstrip("\ufeff").strip()
    candidates = [raw]
    fences = list(FENCE.finditer(raw))
    blocks = []
    for i, mark in enumerate(fences):
        stop = fences[i + 1].start() if i + 1 < len(fences) else len(raw)
        block = raw[mark.end():stop].strip()
        if block and (mark[1] or i % 2 == 0):
            blocks.append((bool(mark[1]), block))
    candidates.extend(code for _, code in sorted(blocks, key=lambda item: not item[0]))
    error = "没有可执行的 Python 代码"
    for candidate in candidates:
        code = candidate.strip()
        if not code:
            continue
        try:
            compile(code, "analysis.py", "exec")
        except (SyntaxError, ValueError) as exc:
            error = str(exc)
            continue
        return code
    raise ValueError(f"源码预检失败：{error}")


def check_calls(code, question):
    """发现会产生错误结果的工具调用，在执行前给出精确修复提示。"""
    import ast
    tree = ast.parse(code)
    aliases = {a.asname or a.name:a.name for node in ast.walk(tree)
               if isinstance(node,ast.ImportFrom) and node.module=="finance_tools" for a in node.names}
    def name(call):
        fn=call.func
        if isinstance(fn,ast.Name):
            return aliases.get(fn.id,fn.id)
        return fn.attr if isinstance(fn,ast.Attribute) else ""
    keys = {"portfolio":"daily", "match_att":"matched","synthetic":"weights",
            "iv_hc1":"coef","cluster_ols":"coef","oaxaca":"gap"}
    for node in ast.walk(tree):
        if isinstance(node,ast.Assign) and isinstance(node.value,ast.Call):
            method=name(node.value)
            if method in keys and any(isinstance(t,(ast.Tuple,ast.List)) for t in node.targets):
                raise ValueError(f"{method} 返回一个字典，不得解包。先 r={method}(...) 再用 r['{keys[method]}'] 等键取值，指标是标量。")
        if isinstance(node,ast.Call) and name(node)=="annual_jones":
            if any(t in question for t in ("年度×行业","行业—年度","年度—行业")) and not any(
                    k.arg=="sector_min" for k in node.keywords):
                raise ValueError("行业年度模型必须传 sector_min=题设阈值，不能直接使用年度结果")
            if "DA_standard" in question and "DA_modified" not in question and not any(
                    k.arg=="standard" and isinstance(k.value,ast.Constant) and k.value.value is True for k in node.keywords):
                raise ValueError("标准 Jones 模型须传 standard=True")


def solve(question, task_dir, workdir=None, manifest=None):
    root, folder = (workdir or task_dir).resolve(), task_dir.resolve()
    catalog = inventory(root) if manifest is None else manifest
    # 仅当题目明确列出数据文件且清单能全部匹配时才缩短清单。
    names = re.findall(r"([\w.-]+\.(?:csv|xlsx?|geojson|json|txt))\b", question, re.I)
    lines = catalog.splitlines()
    if names and all(any(name in line for line in lines) for name in names):
        catalog = "\n".join(line for line in lines if any(name in line for name in names))
    if len(catalog) > 2400:
        catalog = catalog[:2400] + "\n清单未列全，请按需遍历"
    required = set(re.findall(r"`([A-Za-z_]\w*)`",question))
    if not names and required:
        cols = [(len(required.intersection(re.findall(r"'(\w+)'",line))),line) for line in lines]
        if max((n for n,_ in cols), default=0)>0:
            catalog = "\n".join(line for n,line in sorted(cols, reverse=True) if n)[:2400]
    prompt = f"数据清单（只列文件和部分字段）\n{catalog}\n题目\n{question}"
    hint = method_hint(question)
    prompt += "\n" + hint
    from local_ps import local_script
    from local_regression import regression_script
    from local_cases import compute_script
    from local_specs import script
    local = script(question,root) or compute_script(question,root) or local_script(question,root) or regression_script(question,root)
    for attempt in range(-1 if local else 0, 2):
        code = ""
        try:
            raw = local if attempt == -1 else llm(SOLVE, prompt, folder, "repair" if attempt else "solve")
            code = raw
            code = normalize_script(raw, root)
            if code != raw:
                (folder / f"before_fix_{attempt+1}.txt").write_text(raw, encoding="utf8")
            code = extract_code(code)
            code = align_probabilities(code)
            check_calls(code, question)
            for helper in ("synthetic","portfolio","iv_hc1","match_att","annual_jones","binary","monthly_returns","oaxaca","quantile_lp","cluster_ols"):
                if ("import "+helper in hint and re.search(r"(?m)^def\s+"+helper+r"\s*\(", code)):
                    raise ValueError(f"本地已提供 {helper}，直接 from finance_tools import {helper}，不要再定义同名函数")
            answer, metrics = execute(code, root, folder, question)
            break
        except (ValueError, subprocess.TimeoutExpired) as exc:
            with (folder / "run_log.txt").open("a", encoding="utf8") as log:
                print(f"[第 {attempt + 1} 次失败] {str(exc)[-900:]}", file=log)
            (folder / f"attempt_{attempt + 1}.txt").write_text(code, encoding="utf8")
            if attempt == -1:
                continue
            if attempt:
                raise RuntimeError(f"脚本执行或结果校验失败 {str(exc)[-900:]}") from exc
            if isinstance(exc, IncompleteOutput):
                prompt += "\n上次输出不完整。直接重新生成精简可运行的完整脚本，省略非必需图表和注释。"
                continue
            if str(exc).startswith("本地已提供") or "不得解包" in str(exc) or "exclude 不能传供体池" in str(exc):
                prompt += f"\n{exc}。按上述函数签名重写最短完整脚本。"
                continue
            prompt += f"\n修复以下脚本，返回完整代码\n{code}\n错误\n{str(exc)[-900:]}"
    plan = code.splitlines()[0].lstrip("# ") if code.startswith("#") else "详见 analysis.py"
    (folder / "plan.txt").write_text(plan, encoding="utf8")
    (folder / "answer.json").write_text(json.dumps(dict(answer=answer, metrics=metrics),
                                                   ensure_ascii=False), encoding="utf8")
    return dict(plan=plan, answer=answer, metrics=metrics, report="<pre>"+html.escape(answer)+"</pre>",
                run_log=json.dumps(metrics, ensure_ascii=False), code_ok=True, folder=folder)


NUMBER = r"[+-]?[0-9]{1,30}(?:[.][0-9]{1,30})?"


def numeric_grade(answer, reference):
    """仅在用户显式选择单值评分时启用。"""
    rule = re.fullmatch(rf"@numeric\s+({NUMBER})(%?)\s+({NUMBER})", reference.strip())
    if not rule or Decimal(rule[3]) < 0:
        return dict(score=None, rationale="数值规则错误，应为 @numeric 目标值 非负绝对容差")
    value = re.fullmatch(rf"({NUMBER})(%?)", answer.strip())
    if not value or value[2] != rule[2]:
        return dict(score=None, rationale="作答不是同单位的单个数字，请人工复核")
    with localcontext() as precision:
        precision.prec = 64
        diff = abs(Decimal(value[1]) - Decimal(rule[1]))
    passed = diff <= Decimal(rule[3])
    unit = "个百分点" if rule[2] else ""
    return dict(score=10 if passed else 0,
                rationale=f"本地核对，绝对误差 {diff}{unit}，容差 {rule[3]}{unit}",
                deductions=[] if passed else ["超过指定容差"])


def clean_reference(text):
    # 仅移除内嵌媒体载荷，保留 Markdown 图注与所有评分文字。
    return re.sub(r"data:image/[a-z0-9.+-]+;base64,[a-z0-9+/=]+(?:[\r\n]+[a-z0-9+/=]{40,})*",
                  "[内嵌图片]", text, flags=re.I)


def grade_solution(question, ctx, reference, *, pause_on_error=False):
    folder = ctx["folder"]
    grade = dict(score=None, rationale="缺少匹配的参考答案", deductions=[],
                 graded_at=datetime.now().isoformat(timespec="seconds"))
    if reference and reference.strip().startswith("@numeric"):
        grade.update(numeric_grade(ctx["answer"], reference))
        grade.update(version="numeric-1",points=[dict(code="N",group="单值容差",rule="单位一致且绝对误差不超过指定容差",earned=grade["score"],maximum=10,reason=grade["rationale"])])
    elif reference and reference.strip():
        solution = ctx["plan"] + "\n" + ctx["answer"] + "\n" + ctx["run_log"]
        reference = clean_reference(reference)
        if not re.sub(r"!\[[^\]]*\]\(\[内嵌图片\]\)|\[内嵌图片\]", "", reference).strip():
            grade["rationale"] = "仅有图片参考，请人工核对"
            (folder / "grade.json").write_text(json.dumps(grade,ensure_ascii=False), encoding="utf8")
            return grade
        images = [f.name for f in folder.glob("*.png") if f.stat().st_size > 0]
        if images:
            solution += "\n已生成图片文件（仅核实存在，未审阅图像内容）：" + ", ".join(images[:10])
        prompt = STEP_GRADE.format(rules=rubric.instructions(question),question=question, solution=solution, reference=reference)
        try:
            if len(prompt) > 24000:
                raise ValueError("评分材料超出 24000 字符，请拆题")
            try:
                raw = llm(GRADE, prompt, folder, "grade")
                data = rubric.parse(raw,question)
            except (ValueError, KeyError, TypeError) as exc:
                # 重试改用逐行协议，避免相同的 JSON 转义错误。
                retry=re.sub(r"只返回 JSON 对象[^\n]*",
                    "仅输出10行，顺序A1至E2。每行格式：编号|0或1|具体依据。例 A1|1|数据源与题意一致。禁止额外文字。",
                    prompt,count=1)
                raw = llm(GRADE, retry, folder, "grade")
                data = rubric.parse(raw,question)
            grade.update(data)
        except ServiceUnavailable as exc:
            if pause_on_error:
                raise
            grade["rationale"] = f"评分失败，已保留作答。{exc}"
        except Exception as exc:
            grade["rationale"] = "评分失败，已保留作答。" + (str(exc) if type(exc) is ValueError else type(exc).__name__)
    (folder / "grade.json").write_text(json.dumps(grade, ensure_ascii=False), encoding="utf8")
    return grade


def align_probabilities(code):
    """仅为直接由带索引统计量计算的双侧正态 p 值保留 pandas 索引。"""
    import re
    if 'import pandas as pd' not in code:
        return code
    pattern = re.compile(r'(?m)^([ \t]*)(p\w*)\s*=\s*(2(?:\.0)?\s*\*\s*\(1(?:\.0)?\s*-\s*((?:\w+\.)?norm)\.cdf\(np\.abs\((\w+)\)\)\))[ \t]*$')
    def fix(m):
        indent,name,expr,dist,z=m.groups()
        if z==name:
            return m[0]
        extra=''
        if dist=='norm' and not re.search(r'\bimport\s+.*\bnorm\b|\bnorm\s*=',code):
            extra=f'{indent}from scipy.stats import norm\n'
        return (extra+m[0]+f'\n{indent}if isinstance({z},pd.Series):\n'
                f'{indent}    {name}=pd.Series({name},index={z}.index)')
    return pattern.sub(fix,code)
