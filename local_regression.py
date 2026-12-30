"""识别完整、无歧义的单表回归规格。未识别时保留模型解题流程。"""
import re

def regression_script(question,root):
    files=list((root/'data').rglob('*.csv'))
    if len(files)!=1 or files[0].name not in question:
        return
    body=question.split('题目内容：')[-1].strip().removesuffix('---').strip()
    text=re.sub(r'\s+',' ',body)
    formula=r'`(\w+) = ([βπ])0 ((?:\+ [βπ]\d+ \w+(?:×\w+)? )+)\+ [εν]`'
    linear=re.fullmatch('估计 '+formula+'，使用 HC1 稳健标准误。报告全部系数、标准误、p 值、R²、N。',text)
    joint=re.fullmatch(r'使用 (?:`\w+`、?)+ 均非缺失的样本，估计： '+formula+
                       r' 使用 HC1 稳健标准误，对 `(\w+)` 和 `(\w+)` 的系数联合为零做 F 检验。报告 F、分子/分母自由度和 p 值。',text)
    quant=re.fullmatch(r'使用全部 [\d,]+ 个观测，用线性规划求解： '+formula+
                       r' 在 `q=(0\.\d+)` 做分位数回归。报告系数、N、伪 R²。',text)
    match=linear or joint or quant
    if not match or (linear and '按标准正态近似' not in question):
        return
    y=match[1]
    xs=re.findall(r'[βπ]\d+ (\w+(?:×\w+)?)',match[3])
    if len(set(xs+[y]))!=len(xs)+1 or 'const' in xs:
        return
    terms=[term.removesuffix('²').split('×') for term in xs]
    required=re.findall(r'`(\w+)`',text.split('均非缺失')[0]) if joint else []
    required=list(dict.fromkeys(required+[y]+[v for pair in terms for v in pair]))
    path=files[0].relative_to(root).as_posix()
    code=f"""import pandas as pd
import numpy as np
df=pd.read_csv({path!r}).dropna(subset={required!r}).copy()
xs={xs!r}
y={y!r}
for term in xs:
    if term.endswith('²'):
        df[term]=df[term[:-1]]**2
    elif '×' in term:
        a,b=term.split('×')
        df[term]=df[a]*df[b]
"""
    if quant:
        note='含截距的线性规划分位数回归，q='+quant[4]
        count=int(re.search(r'全部 ([\d,]+)',text)[1].replace(',',''))
        code+=f"""from finance_tools import quantile_lp
if len(df)!={count}:
    raise ValueError("题面样本与数据不一致")
r=quantile_lp(df,y,xs,{float(quant[4])!r})
metrics=dict(N=r['n'],伪R2=r['pseudo_r2'],**r['coef'])
"""
    else:
        code+="""import statsmodels.api as sm
X=sm.add_constant(df[xs].astype(float),has_constant='add')
if np.linalg.matrix_rank(X)!=X.shape[1]:
    raise ValueError("设计矩阵秩不足")
fit=sm.OLS(df[y],X).fit(cov_type='HC1',use_t=False)
metrics=dict(N=int(fit.nobs),R2=float(fit.rsquared))
"""
        if joint:
            keys=[joint[4],joint[5]]
            if not set(keys)<=set(xs) or len(set(keys))!=2:
                return
            note='HC1 联合 F 检验，原假设为 '+','.join(keys)+' 的系数均为零'
            code+=f"""R=np.eye(len(X.columns))[[X.columns.get_loc(key) for key in {keys!r}]]
test=fit.f_test(R)
metrics.update(F=float(test.fvalue),分子自由度=int(test.df_num),分母自由度=int(test.df_denom),p=float(test.pvalue))
"""
        else:
            note='含截距 OLS，HC1 稳健标准误，双侧正态检验'
            code+="""for key in X.columns:
    metrics[key+'_系数']=float(fit.params[key])
    metrics[key+'_标准误']=float(fit.bse[key])
    metrics[key+'_p']=float(fit.pvalues[key])
"""
    return '# '+note+'\n'+code+f"""def fmt(key,v):
    if key=='p' or key.endswith('_p'):
        return '<0.001' if v<0.001 else f'{{v:.4f}}'
    return str(v) if isinstance(v,int) else f'{{v:.6f}}'
answer={note!r}+'。'+'，'.join(key+'='+fmt(key,v) for key,v in metrics.items())
"""
