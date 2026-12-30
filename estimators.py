"""按题面参数计算。无题号、参考答案或历史分数输入。"""
import numpy as np
import pandas as pd
from scipy.stats import norm,chi2
from scipy.optimize import minimize
import statsmodels.api as sm

def log(x):
    if np.asarray(x<=0).any(): raise ValueError('对数变量必须为正数')
    return np.log(x)

def report(names,b,se,n):
    if not np.all(np.isfinite(se)) or min(se)<=0:raise ValueError('标准误无效')
    r={'N':int(n)}
    for name,val,err in zip(names,b,se):
        p=2*norm.sf(abs(val/err))
        r[name]=f'系数 {val:.8f}，SE {err:.8f}，双侧 p '+(f'{p:.7e}' if p else '<1e-300')
    return r

def cr0(y,x,ids,names):
    if np.linalg.matrix_rank(x)!=x.shape[1]:raise ValueError('回归矩阵不满秩')
    fit=sm.OLS(y,x).fit(cov_type='cluster',cov_kwds=dict(groups=np.asarray(ids),use_correction=False))
    stats=report(names,fit.params,fit.bse,len(y))
    stats['变换后中心化R²']=float(1-fit.ssr/np.sum((y-y.mean())**2))
    return stats

def balanced(d,key,start,end):
    d=d[d.year.between(start,end)].sort_values([key,'year']).copy()
    if d.duplicated([key,'year']).any():raise ValueError('面板键重复')
    return d[d.groupby(key).year.transform('size')==end-start+1].copy()

def within(a,ids,years=None):
    v=a-a.groupby(ids).transform('mean')
    if years is not None:v=v-a.groupby(years).transform('mean')+a.mean()
    return v

def panel(d,start,end,mode):
    d=balanced(d[['id','year','fare','passen','bmktshr']].dropna(),'id',start,end)
    a=pd.DataFrame({'y':log(d.fare),'bmktshr':d.bmktshr,'ln(passen)':log(d.passen)})
    v=within(a,d.id,d.year if mode=='two' else None)
    extra={}
    if mode=='random':
        means=a.groupby(d.id).mean()
        m,t,k=len(means),end-start+1,a.shape[1]-1
        e=sm.OLS(v.y,v.iloc[:,1:]).fit().ssr/(len(a)-m-k)
        u=max(0,sm.OLS(means.y,sm.add_constant(means.iloc[:,1:])).fit().ssr/(m-k-1)-e/t)
        theta=1-np.sqrt(e/(e+t*u))
        extra=dict(e=float(e),u=float(u),theta=float(theta))
        v=a-theta*a.groupby(d.id).transform('mean')
        v.insert(1,'const',1-theta)
    return {**cr0(v.y.to_numpy(),v.iloc[:,1:].to_numpy(),d.id,v.columns[1:]),**extra}

def fish(d,zcols,reduced):
    controls=['mon','tues','wed','thurs']
    d=d[['totqty',*controls,*zcols]+([] if reduced else ['avgprc'])].dropna()
    y=log(d.totqty).to_numpy()
    z=sm.add_constant(d[controls+zcols]).astype(float)
    if reduced:
        fit=sm.OLS(y,z).fit(cov_type='HC1')
        return dict(report(z.columns,fit.params,fit.bse,len(y)),R2=float(fit.rsquared))
    x=sm.add_constant(d[controls]).assign(D=log(d.avgprc))
    h=z.to_numpy()@np.linalg.lstsq(z,x,rcond=None)[0]
    if np.linalg.matrix_rank(h)<h.shape[1]:raise ValueError('工具投影秩不足')
    b=np.linalg.lstsq(h,y,rcond=None)[0]
    residual=y-x.to_numpy()@b
    influence=np.linalg.solve(h.T@h,h.T)*residual
    r=report(x.columns,b,np.linalg.norm(influence,axis=1),len(y))
    if len(zcols)>1:
        j=len(y)*sm.OLS(residual,z).fit().rsquared
        r.update(Sargan=float(j),df=len(zcols)-1,p=float(chi2.sf(j,len(zcols)-1)),
                 解释='检验工具的联合限制，未拒绝也不能证明每个工具都外生。')
    return r

def did(d,start,end,policy,lo,hi,use_log):
    d=balanced(d[['city','year','ez','uclms']],'city',start,end)
    path=d.pivot(index='city',columns='year',values='ez')
    treat=path.index[path.eq((path.columns>=policy).astype(int),axis=1).all(axis=1)]
    ctrl=path.index[path.eq(0).all(axis=1)]
    if not len(treat) or not len(ctrl):raise ValueError('未找到完整处理或对照路径')
    d=d[d.city.isin(treat.union(ctrl)) & d.year.between(lo,hi)].dropna()
    if len(d)!=(len(treat)+len(ctrl))*(hi-lo+1):raise ValueError('窗口不平衡')
    a=pd.DataFrame({'y':log(d.uclms) if use_log else d.uclms,
                    'D':(d.city.isin(treat)&(d.year>=policy)).astype(float)})
    v=within(a,d.city,d.year)
    r=cr0(v.y.to_numpy(),v[['D']].to_numpy(),d.city,['处理×政策后'])
    del r['变换后中心化R²']
    return dict(r,处理个体=len(treat),对照个体=len(ctrl))

def synth(d,target,start,pool,lo,hi,penalty,scale,mode):
    if target in pool or len(set(pool))!=len(pool) or hi>=start or penalty<0:
        raise ValueError('捐赠池或训练期错误')
    df=d.pivot(index='year',columns='city',values='uclms').sort_index()[[target,*pool]]
    df=log(df) if scale=='log' else df/float(scale)
    if df.isna().any().any() or not set(range(lo,hi+1))<=set(df.index):raise ValueError('缺失城市年度')
    pre=df.index<start
    def fit(unit,donors):
        train=df.loc[lo:hi]
        x=train[donors].to_numpy()
        y=train[unit].to_numpy()
        n=len(donors)
        def loss(w):
            v=x@w-y
            return v@v+penalty*(w@w),2*(x.T@v+penalty*w)
        res=minimize(loss,np.ones(n)/n,jac=True,method='SLSQP',bounds=[(0,1)]*n,
                     constraints={'type':'eq','fun':lambda w:w.sum()-1,'jac':lambda w:np.ones(n)},
                     options={'ftol':1e-13,'maxiter':1500})
        if not res.success or abs(sum(res.x)-1)>1e-7:raise ValueError('合成权重未收敛')
        gap=df[unit]-df[donors]@res.x
        rms=lambda s:float(np.sqrt(np.mean(s*s)))
        before=rms(gap[pre])
        return res.x,gap,before,rms(gap[~pre])/before if before else None
    w,g,r,ratio=fit(target,pool)
    out={f'权重[{i}]':float(v) for i,v in zip(pool,w)}
    out['前期RMSPE']=r
    if mode in ('path','drop'):out['后期平均缺口']=float(g[~pre].mean())
    if mode=='path':out['首年缺口']=float(g.loc[start])
    if mode=='hold':out['留出缺口']=float(g.loc[start-1])
    if mode in ('hold','placebo'):out['后期/前期RMSPE']=ratio
    if mode=='drop':
        removed=pool[next(i for i,v in enumerate(w) if w.max()-v<1e-10)]
        rest=[i for i in pool if i!=removed]
        v,delta,b,_=fit(target,rest)
        out.update({f'移除后权重[{i}]':float(k) for i,k in zip(rest,v)})
        out.update(移除对象=removed,重估前期RMSPE=b,重估后期平均缺口=float(delta[~pre].mean()))
    if mode=='placebo':
        ratios={i:fit(i,[j for j in pool if j!=i])[3] for i in pool}
        out.update({f'安慰剂比值[{i}]':v for i,v in ratios.items()})
        out['安慰剂p']=(1+sum(v>=ratio for v in ratios.values()))/(1+len(pool))
    return out

def roa(d,start,end,year):
    d=d.rename(columns={'fy':'year'})
    d=balanced(d,'cik',start,end)
    lag=d[['cik','year','A','S','AR']].copy()
    lag.year+=1
    a=d.merge(lag,on=['cik','year'],suffixes=('','_lag'),validate='1:1')
    a=a[a.year==year].dropna(subset=['A_lag','S','S_lag','AR','AR_lag','NI','CFO','PPE'])
    b=a.A_lag
    if (b<=0).any():raise ValueError('期初资产无效')
    x=np.column_stack([np.ones(len(a)),1e9/b,(a.S-a.S_lag-a.AR+a.AR_lag)/b,a.PPE/b])
    da=abs(sm.OLS((a.NI-a.CFO)/b,x).fit().resid)
    profit=a.NI/b
    high=profit>=profit.median()
    return dict(分界值=float(profit.median()),高组N=int(high.sum()),低组N=int((~high).sum()),
                高组平均绝对DA=float(da[high].mean()),低组平均绝对DA=float(da[~high].mean()),
                高减低=float(da[high].mean()-da[~high].mean()))
