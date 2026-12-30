"""仅由题面明确公式匹配计算模板，遇到额外要求回退常规流程。"""
import re,csv

def source(root,columns):
    paths=[]
    for path in (root/'data').rglob('*.csv'):
        try:
            with path.open(encoding='utf-8-sig') as f:
                if set(columns)<=set(next(csv.reader(f),[])):
                    paths.append(path.relative_to(root).as_posix())
        except (UnicodeError,OSError,csv.Error):
            continue
    if len(paths)==1:return paths[0]

def compute_script(question,root):
    body=question.split('题目内容：')[-1].strip().removesuffix('---').strip()
    task=body.split('【本题要求】')[-1]
    definition=re.match(r'【变量定义】(\w+) = (\w+)/(\d+)\n',body)
    finish="""\nanswer=note+'。'+'；'.join(str(k)+'='+str(v) for k,v in metrics.items())"""
    if definition:
        name,raw,div=definition.groups()
        task=body[definition.end():]
        group=re.fullmatch(r'按 `(\w+)` 分组，报告(?:每组 N 和 | N，以及 )`'+name+r'` (均值|的均值和中位数)。',task)
        model=re.fullmatch(r'(?:使用 `(\w+)` 非缺失样本，|按 `(\w+)=0` 和 `\2=1` 分别)?估计 `'+name+r' = β0 ((?:\+ β\d+ \w+ )+)\+ ε`，使用 HC1 稳健标准误。报告(?:全部系数、标准误、p 值、R²、N|两组 N、全部系数、标准误和 p 值)。',task)
        if not group and not (model and '按标准正态近似' in question):return
        xs=[group[1]] if group else re.findall(r'β\d+ (\w+)',model[3])
        flags=[] if group else [x for x in [model[1],model[2]] if x]
        path=source(root,[raw,*xs,*flags])
        if not path:return
        code=f"""# 按题面比例构造变量
import pandas as pd
df=pd.read_csv({path!r}).dropna(subset={list(set([raw,*xs,*flags]))!r}).copy()
df[{name!r}]=df[{raw!r}]/{int(div)}
note={f'{name} = {raw}/{div}'!r}
metrics={{}}
"""
        if group:
            return code+f"""for key,g in df.groupby({xs[0]!r}):
    p='{xs[0]}='+str(key)+' '
    metrics[p+'N']=len(g)
    metrics[p+'均值']=float(g[{name!r}].mean())
    if {bool('中位数' in task)}:
        metrics[p+'中位数']=float(g[{name!r}].median())
"""+finish
        return code+f"""import statsmodels.api as sm
import numpy as np
note+='，含截距 OLS，HC1 标准误，双侧正态 p 值'
group={model[2]!r}
for key,d in (df.groupby(group) if group else [('',df)]):
    prefix=f'{{group}}={{key}} ' if group else ''
    X=sm.add_constant(d[{xs!r}],has_constant='add')
    if np.linalg.matrix_rank(X)<X.shape[1]:raise ValueError('设计矩阵秩不足')
    fit=sm.OLS(d[{name!r}],X).fit(cov_type='HC1',use_t=False)
    metrics[prefix+'N']=len(d)
    metrics[prefix+'R²']=round(float(fit.rsquared),6)
    for k in X:
        p=fit.pvalues[k]
        metrics[prefix+k]=f"系数 {{fit.params[k]:.6f}}，标准误 {{fit.bse[k]:.6f}}，p="+('<0.001' if p<.001 else f'{{p:.4f}}')
"""+finish
    sc=re.fullmatch(r'预测变量为 `(\w+)` 在 ([\d、]+) 年的值，未标准化。报告权重最大的 (\d+) 个州、权重超过 0.01 的州数、前期 RMSPE。',task)
    spec=re.search(r'以 (.+?) 为处理州，(\d+) 年为处理时点，其余 (\d+) 个州为捐赠池',body)
    if sc and spec and 'Σw_j=1' in body:
        path=source(root,['state','year',sc[1]])
        if not path:return
        windows=[(sc[1],int(y),int(y)) for y in sc[2].split('、')]
        return f"""# 按州名匹配处理组，未标准化
import pandas as pd
from finance_tools import synthetic
df=pd.read_csv({path!r})
state={spec[1]!r}
if state not in set(df.state) or df.state.nunique()!={int(spec[3])+1}:raise ValueError('处理州或捐赠池不符')
r=synthetic(df,'state','year',{sc[1]!r},state,{int(spec[2])},{windows!r},None,standardize=False)
metrics=dict(list(r['weights'].items())[:{int(sc[3])}])
metrics.update(超过阈值州数=r['count'],前期RMSPE=r['rmspe'])
note='未标准化合成控制，权重降序'
"""+finish
    year=re.fullmatch(r'报告 (\d+)—(\d+) 年各年 N 和 `\|DA_(standard|modified)\|` 均值。',task)
    quart=task=='按 `lag_assets` 的四分位数将全样本分为 Q1—Q4，报告每组 N、`DA_modified` 均值和 `|DA_modified|` 均值。'
    period=re.search(r'样本为 (\d+)—(\d+) 年有上年数据',body)
    if (year or quart) and period and all(k in body for k in ['标准 Jones','Δ短期债务','1%/99%','含常数项','drev_adj']):
        path=source(root,['firm_id','year','assets','revenue','ppe','current_assets'])
        if not path:return
        lo,hi=map(int,period.groups())
        standard=bool(year and year[3]=='standard')
        return f"""# 先保留基期，再构造滞后与差分。使用原始滞后资产分组。
import pandas as pd
from finance_tools import annual_jones
df=pd.read_csv({path!r})
d,_=annual_jones(df[df.year.between({lo-1},{hi})],standard={standard})
if d.year.min()!={lo}:raise ValueError('缺少起始年样本')
note='{"标准" if standard else "修正"} Jones，年度含截距，合并样本缩尾'
if {quart}:
    groups=pd.qcut(d.lag_assets,4,labels=['Q1','Q2','Q3','Q4'])
else:
    d=d[d.year.between({int(year[1]) if year else lo},{int(year[2]) if year else hi})]
    groups=d.year
metrics={{}}
for key,g in d.groupby(groups,observed=True):
    metrics[str(key)+' N']=len(g)
    if {quart}:metrics[str(key)+' DA均值']=float(g.DA.mean())
    metrics[str(key)+' |DA|均值']=float(g.DA.abs().mean())
"""+finish
