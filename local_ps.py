"""只接受明确的二元阈值定义、完整协变量与已支持的估计规格。"""
import re

def local_script(question,root):
    if '【本组共用条件】' not in question or '【本题要求】' not in question:
        return
    head,body=question.split('【本题要求】',1)
    shared=head.split('【本组共用条件】',1)[1].strip()
    spec=re.fullmatch(r'以下\s*\d+\s*[-—至]\s*\d+\s*题均使用全样本，处理变量定义为 `(\w+)\s*=\s*1` 若 `(\w+)(?:≥|>=)(\d+)`，否则为 0；结果变量为 `(\w+)`；匹配协变量为 ((?:`\w+`、?)+)。',shared)
    files=list((root/'data').rglob('*.csv'))
    if len(files)!=1 or files[0].name not in head:
        return
    expected=None
    required=[]
    if spec:
        name,source,threshold,outcome,columns=spec.groups()
        op='>='
    else:
        other=re.fullmatch(r'以下\s*\d+\s*[-—至]\s*\d+\s*题均使用 *(?:全部|((?:`\w+`、?)+) 均非缺失的) ([\d,]+) 个观测，处理变量为 `(\w+)`(?:（`(\w+)(>=|≥|>)(\d+)`）)?，结果变量为 `(\w+)`，匹配协变量为 ((?:`\w+`、?)+)。',shared)
        if not other:
            return
        required,count,name,source,op,threshold,outcome,columns=other.groups()
        required=re.findall(r'`(\w+)`',required or '')
        expected=int(count.replace(',',''))
        if op=='≥':
            op='>='
    xs=re.findall(r'`(\w+)`',columns)
    if len(set(xs+[outcome,name]))!=len(xs)+2:
        return
    if any(word in body for word in ('另','此外','绘制','改用','不放回','probit','置信区间','标准误','显著性','导出')):
        return
    options={}
    if '伪 R²' in body and 'AUC' in body and 'logit' in head.lower():
        eq=re.search(r'`(\w+) = β0 (.*?) \+ ε`',body)
        if not eq or eq[1]!=name or eq[2]!=' '.join(f'+ β{i} {x}' for i,x in enumerate(xs,1)):
            return
        mode='model'
    elif '倾向得分的均值、最小值、最大值' in body and '倾向得分分布' in head:
        mode='distribution'
    elif 'logit 倾向得分' not in body:
        return
    elif '有放回' in body:
        m=re.search(r'1:(\d+)、有放回、卡尺 (\d+(?:\.\d+)?) 的最近邻匹配',body)
        if not m or ('SMD' not in body and '距离并列取文件中行序更靠前' not in body):
            return
        options=dict(k=int(m[1]),caliper=float(m[2]))
        mode='balance' if 'SMD' in body else 'match'
        if mode=='balance' and ('Σw−1' not in body or options['k']!=1):
            return
    elif 'Hajek' in body and 'ATT' in body:
        mode='ipw'
        if '删除' in body:
            bounds=re.search(r'`p<(0\.\d+)` 或 `p>(0\.\d+)`',body)
            if not bounds:
                return
            options['trim']=tuple(map(float,bounds.groups()))
        elif 'p/(1-p)' not in body:
            return
    elif '落在对方取值范围之外' in body:
        mode='support'
    else:
        return
    path=files[0].relative_to(root).as_posix()
    required=list(dict.fromkeys(required+[source or name,outcome,*xs]))
    build=''
    definition=name
    if source:
        definition=f'{name}=1 当 {source}{op}{threshold}'
        build=f'df[{name!r}]=(df[{source!r}]{op}{int(threshold)}).astype(int)'
    method=dict(model='无惩罚 Logit 和样本内 AUC',distribution='分组分布',support='共同支撑',
                ipw='Hajek ATT，处理权重1，对照按p/(1-p)组内归一',match='有放回近邻匹配，处理个体等权',
                balance='有放回近邻匹配，按匹配频数计算样本方差和SMD')[mode]
    note=f"Logit 处理变量 {definition}，协变量 {','.join(xs)}，结果 {outcome}。{method} {options or ''}。"
    return f"""# {note}
import pandas as pd
from finance_tools import propensity_stats
df=pd.read_csv({path!r}).dropna(subset={required!r}).copy()
expected={expected!r}
if expected is not None and len(df)!=expected:
    raise ValueError("有效样本与题面不一致，复核缺失值和数据版本")
{build}
metrics=propensity_stats(df,{name!r},{xs!r},{outcome!r},{mode!r},**{options!r})
answer={note!r}+'，'.join(f'{{key}}={{value}}' for key,value in metrics.items())
"""
