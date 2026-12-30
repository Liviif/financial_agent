"""固定规则先于作答判定，模型只返回逐点证据，程序负责汇总。"""
import json,re
VERSION='points-1.1'
GROUPS=['数据与样本','方法与计算','核心结果','补充结果','交付质量']
CODES='A1 A2 B1 B2 C1 C2 D1 D2 E1 E2'.split()
def rules(q):
    t=q.split('题目内容：')[-1].split('【本题要求】')[-1]
    c,d='主要数值或结论','其余小问或分组结果'
    if '捐赠池仅' in t and 'RMSPE' in t:
        c,d='指定捐赠池与权重','题设要求的误差、缺口与诊断量'
    elif 'Pearson' in t and 'Spearman' in t:
        c,d='Pearson 与样本量','Spearman 相关系数'
    elif 'ROA' in t and '平均 |DA|' in t:
        c,d='分界值与各组样本量','各组绝对应计均值与差值'
    elif '合成控制' in q and 'RMSPE' in t:
        c,d='供体及权重','供体数与拟合误差'
    elif 'DA_' in t:
        c,d='逐组样本数','应计统计量'
    elif 'ATT' in t:
        c,d='匹配人数或权重统计','处理效应 ATT'
    elif '标准误' in t and '系数' in t:
        c,d='系数与标准误','p 值及题目要求的拟合统计量'
    elif '均值' in t and 'N' in t:
        c,d='各组样本量','各组均值及其他统计量'
    labels=['数据源与变量选择正确','样本范围、分组与缺失处理正确','模型或计算公式正确','估计步骤、权重或统计口径正确',
            c+'至少一半正确',c+'全部正确',d+'至少一半正确',d+'全部正确',
            '要求的字段齐全且能对应题目','单位、精度与解释符合要求']
    if '只输出单个' in t:
        labels[6:8]=['方向或符号正确','数量级正确']
    return [dict(code=k,group=GROUPS[i//2],rule=v) for i,(k,v) in enumerate(zip(CODES,labels))]

INSTRUCTIONS="""每项 0 或 1 分。逐项引用实际作答与参考值或具体方法，说明得分或扣分依据。缺报计入分母；全部正确必须同时满足至少一半正确。只有一个结果时D1检验方向或符号，D2检验数量级；无分组时核验全样本。按题面精度和容差比较。单位可唯一换算时先换算核对C、D，单位误报仅扣E2，不重复扣分；变量定义错误不是单位误报。未实质作答全部0分。无需解释时只核验单位和精度。不要提供总分。"""
def instructions(q):
    return INSTRUCTIONS+'\n'+'\n'.join(r['code']+' '+r['rule'] for r in rules(q))

def parse(raw,q):
    raw=raw.strip()
    if raw.startswith('A1|') or raw.startswith('A1 |'):
        pairs={}
        for line in raw.splitlines():
            m=re.fullmatch(r'([A-E][12])\s*\|\s*([01])\s*\|\s*(.+)',line.strip())
            if not m or m[1] in pairs:raise ValueError('逐行评分格式或编号错误')
            pairs[m[1]]=[int(m[2]),m[3]]
        raw=json.dumps(pairs)
    pos=raw.find('{')
    if pos<0:raise ValueError('缺评分对象')
    def unique(pairs):
        if len(pairs)!=len(dict(pairs)):raise ValueError('重复评分项')
        return dict(pairs)
    decoder=json.JSONDecoder(object_pairs_hook=unique)
    try:obj,_=decoder.raw_decode(raw,pos)
    except json.JSONDecodeError:
        # 只清除字符串外的尾逗号，保留理由原文。
        clean=re.sub(r'("(?:[^"\\]|\\.)*")|,(?=\s*[}\]])',lambda m:m[1] or '',raw[pos:])
        obj,_=decoder.raw_decode(clean)
    if set(obj)!=set(CODES):raise ValueError('需完整的十个检查点')
    rows=rules(q)
    for row in rows:
        v=obj[row['code']]
        if (not isinstance(v,list) or len(v)!=2 or type(v[0]) is not int or v[0] not in (0,1)
            or not isinstance(v[1],str) or not v[1].strip()):
            raise ValueError('每项必须为 [0或1,具体依据]')
        row.update(earned=v[0],reason=v[1].strip(),maximum=1)
    for k in ('C','D'):
        if obj[k+'1'][0]<obj[k+'2'][0]:raise ValueError('分组正确比例矛盾')
    lost=[r['code']+' '+r['reason'] for r in rows if not r['earned']]
    return dict(version=VERSION,points=rows,score=sum(r['earned'] for r in rows),
                rationale='；'.join(lost) or '全部 10 个检查点通过',deductions=lost)

def panel(record,question=''):
    from html import escape
    def e(s):return escape(str(s))
    pts=record.get('points') or []
    score=record.get('score')
    reason=e(record.get('rationale') or '尚无评分。请在作答完成后提供对应参考答案。')
    if not pts and score is not None:
        intro='历史整体评分 · 旧版按与参考答案的符合程度给 0–10 分，未记录分项。以下新规则仅供对照，上传参考答案续跑可重新评分。'
    elif record.get('status')=='error':
        intro='执行失败 · 未计入已评均分。以下为评分标准，尚无判分。'
    elif record.get('version',record.get('rubric_version'))=='numeric-1':
        intro='单值题 · 使用参考文件明确给出的容差。达标 10 分，超差 0 分，格式错误待复核。'
    else:
        intro='综合题 · 每个检查点 1 分。缺报计入分母，可换算的单位误报只扣 E2。'
    title=e(record.get('qid',''))+'　'+e(record.get('title','评分明细'))
    total='未评分' if score is None else f'{score} / 10'
    content=f'<h3 style="color:#174260">{title}　<span style="color:#00766d">{total}</span></h3><p style="color:#52687b">{intro}</p>'
    if not pts or score!=10:
        content+=f'<p style="color:#955525">{reason}</p>'
    if not pts and not question:
        return content
    content+='<table width="100%" cellspacing="2" cellpadding="7"><tr bgcolor="#dfebf4"><th width="17%">维度</th><th width="35%">评分规则</th><th width="10%">得分</th><th width="38%">判分依据</th></tr>'
    for r in pts or rules(question):
        v=r.get('earned')
        col='#fff1e4' if v==0 else '#ebf8f4' if v is not None else '#f2f5fa'
        mark='—' if v is None else str(v)+'/'+str(r['maximum'])
        content+=f'<tr bgcolor="{col}"><td>{e(r["group"])}</td><td><b>{e(r["code"])}</b>　{e(r["rule"])}</td><td align="center"><b>{mark}</b></td><td>{e(r.get("reason","—"))}</td></tr>'
    return content+'</table>'
