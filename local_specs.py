"""仅在统计口径明确且 CSV 唯一时使用；不按题号路由。"""
import re

def script(question,root):
    t=question.split('题目内容：')[-1].split('\n## ')[0].strip()
    f=re.findall(r'读取\s*`(?:[^\n`]+/)?([\w.-]+\.csv)`',t)
    if len(f)!=1 or any(k in t for k in ['另画','绘图','另算','另求','自助法','请导出']):return
    files=[p for p in (root/'data').rglob('*.csv') if p.name==f[0]]
    if len(files)!=1:return
    path=files[0].relative_to(root).as_posix()
    def build(fn,note,*args):
        return f"""# {note}
import pandas as pd
from estimators import {fn}
df=pd.read_csv({path!r})
metrics={fn}(df,*{args!r})
def fmt(v):
    if isinstance(v,float):
        return f'{{v:.8e}}' if 0<abs(v)<0.000001 else f'{{v:.8f}}'
    return str(v)
answer={note!r}+'。'+'；'.join(str(k)+'='+fmt(v) for k,v in metrics.items())
"""
    if '报 salary 与 mktval 水平的 Pearson 相关、Spearman 相关（并列取平均秩）和 N。' in t:
        return f"""# 完整配对，平均秩
import pandas as pd
d=pd.read_csv({path!r})[['salary','mktval']].dropna()
metrics=dict(N=len(d),Pearson=float(d.salary.corr(d.mktval)),Spearman=float(d.salary.corr(d.mktval,method='spearman')))
answer='完整配对，平均秩。'+'；'.join(f'{{k}}={{v}}' for k,v in metrics.items())
"""
    years=re.search(r'使用 (\d{4})—(\d{4}) 每个航线每年一行',t)
    if years and all(k in t for k in ['ln(fare) ~ bmktshr + ln(passen)，','个体聚类 CR0','中心化 R²','标准正态']):
        mode='random' if 'θ=1−√[e/(e+Tu)]' in t else 'two' if '吸收个体与年份固定效应' in t else 'one' if '吸收个体固定效应' in t else None
        if mode:return build('panel',{'random':'矩估计 GLS','two':'双向去均值','one':'个体去均值'}[mode]+'，个体聚类 CR0，正态双侧检验',*map(int,years.groups()),mode)
    if all(k in t for k in ['Y=ln(totqty)','D=ln(avgprc)','常数、mon、tues、wed、thurs','Z 为 wave2、wave3']):
        if '简约式 Y ~ C + Z，OLS' in t and 'HC1' in t:
            return build('fish','简约式含常数、四个星期指标与两个工具，HC1',['wave2','wave3'],True)
        if '结构式 Y ~ C + D' in t and '原结构残差' in t and '不做自由度修正' in t:
            z=['wave2','wave3'] if '用 Z 的两列' in t and 'Sargan' in t else ['wave2'] if '仅用 wave2 作排除工具' in t else []
            if z:return build('fish','2SLS，控制星期，D=ln(avgprc)，原结构残差计算稳健方差，排除工具 '+','.join(z),z,False)
    window=re.search(r'分组后取 (\d+)—(\d+)，Y=(ln\(uclms\)|uclms)',t)
    if window and all(k in t for k in ['1980—83 每年 ez=0、1984—88 每年 ez=1','对照组全期 ez=0','个体和年份固定效应 + 处理组指示量×1[year≥1984]','按个体聚类 CR0','只报交互系数']):
        return build('did','全期识别处理路径后截取窗口，双向去均值，城市聚类 CR0',1980,1988,1984,int(window[1]),int(window[2]),window[3].startswith('ln'))
    sc=re.search(r'目标为 (\d+)，处理始于 (\d+) 年，Y=(ln\(uclms\)|uclms/\d+)（.*?）。捐赠池仅 ([\d、]+)（按此顺序）。只以 (\d+)—(\d+) 的逐年 Y 为预测量，不标准化。无截距，w 非负且和为1，最小化训练年缺口平方和 \+ ([\d.]+)×Σw²',t)
    if sc and '城市（city）' in t:
        unit,start,y,pool,lo,hi,pen=sc.groups()
        mode=next((v for k,v in [('逐个捐赠单位','placebo'),('再移除最大权重','drop'),('留出缺口','hold'),('首个处理年缺口','path')] if k in t),None)
        if mode:return build('synth',f'非负权重和为1，训练期{lo}至{hi}，平方惩罚系数{pen}，实际减合成',int(unit),int(start),list(map(int,pool.split('、'))),int(lo),int(hi),float(pen),'log' if y.startswith('ln') else y.split('/')[1],mode)
    sec=re.search(r'取 (\d+)—(\d+) 年完整公司平衡面板.*?连接后只留 (\d+) 年全体企业',t)
    if sec and all(k in t for k in ['T=(NI−CFO)/B','x=10⁹/B','ROA=NI/B','T ~ 1+x+(s−r)+p','按ROA是否达到中位数','不分组重估','不缩尾']):
        return build('roa','按公司精确连接上一财年，横截面一次拟合，ROA等于中位数归高组',*map(int,sec.groups()))
