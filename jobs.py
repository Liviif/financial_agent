"""桌面任务。单题和题库统一使用批处理引擎。"""
import json
import shutil
from pathlib import Path
import chain
import batch
from output_manager import new_task_dir, read_meta, write_meta
from settings import OUTPUT_DIR, MODEL

def load(path):
    raw=Path(path).read_bytes()
    try:
        return raw.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        return raw.decode('gb18030').strip()

def split(question, reference):
    if not question.strip():
        raise ValueError('请填写题目或导入文件')
    pre,qs=batch.parse_questions(question)
    if not qs:
        pre,qs='', [dict(qid='Q01',title='单题分析',body=question)]
    keys={q['qid'] for q in qs}
    if len(keys)!=len(qs):
        raise ValueError('题号重复')
    answers=None
    if reference:
        common,rows=batch.parse_questions(reference)
        if not rows and len(keys)==1:
            answers={qs[0]['qid']:reference}
        else:
            answers={r['qid']:(common+'\n'+(r['body'] or r['title'])).strip() for r in rows}
            if len(rows)!=len(answers) or set(answers)!=keys or not all(answers.values()):
                raise ValueError('题库与参考答案需用相同且不重复的 ### Q01 等题号分隔，且答案不能为空。')
    return pre,qs,answers

def inputs(paths,ref):
    result={}
    for p in paths:
        if p.is_dir() and OUTPUT_DIR.resolve().is_relative_to(p.resolve()):
            raise ValueError('数据目录不能包含结果目录')
        for file in (p.rglob('*') if p.is_dir() else [p]):
            rel=file.relative_to(p.parent)
            if any(part.startswith('.') for part in rel.parts) or file.is_symlink() or file.is_dir():
                continue
            if ref and file.samefile(ref):
                continue
            if rel in result and result[rel]!=file:
                raise ValueError(f'数据重名，请分目录导入 {rel}')
            result[rel]=file
    return result

def run(question, paths, ref, old, redo, notify):
    if old:
        question=read_meta(old)['question']
    reference=load(ref) if ref else ''
    if ref and not reference:
        raise ValueError('参考答案为空')
    pre,qs,answers=split(question,reference)
    sources=inputs(paths,ref) if not old else {}
    if paths and not old and not sources:
        raise ValueError('所选数据目录没有可用文件')
    dest=new_task_dir(question)
    try:
        write_meta(dest,question,'running')
        (dest/'question.md').write_text(question,encoding='utf8')
        notify(dest)
        if old:
            if (old/'data').exists():
                shutil.copytree(old/'data',dest/'data')
            items=batch.read_batch_meta(old)['items']
            skip={it["qid"] for it in items if it.get("score")!=10} if redo else set()
            for sub in old.glob('Q[0-9]*_*'):
                if sub.name.split('_')[0] in skip or not batch.saved_context(sub):
                    continue
                target=dest/sub.name
                target.mkdir()
                for f in sub.iterdir():
                    if f.is_file() and (f.name in ('answer.json','analysis.py','run_log.txt','plan.txt') or f.suffix.lower() in ('.csv','.png')):
                        shutil.copy2(f,target/f.name)
        else:
            for name,file in sources.items():
                target=dest/'data'/name
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(file,target)
        batch.solve_batch(dest,pre,qs,question.splitlines()[0][:60],answers,prior=old)
        return dest
    except Exception as exc:
        write_meta(dest,question,'error',str(exc))
        raise

def probe():
    from openai import OpenAI
    with OpenAI(api_key=chain.API_KEY,base_url=chain.BASE_URL,timeout=60,max_retries=0) as client:
        response=chain.request_chat(client,[dict(role="user",content="Reply OK only")],1024)
    if not response.choices or not response.choices[0].message.content:
        raise ValueError('接口未返回正文，请检查服务及思考设置')
    return response.model or MODEL
