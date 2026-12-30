"""可复用的计量与组合计算。输入由解题脚本按题意指定。"""
import numpy as np
import pandas as pd


def iv_hc1(df, y, endog, controls, instruments, *, debiased=True):
    """含截距，单内生变量。第一阶段报告稳健 Wald / 排除工具数。"""
    from linearmodels.iv import IV2SLS
    import statsmodels.api as sm
    from scipy.stats import t
    cols = [y, endog, *controls, *instruments]
    if not instruments or len(set(cols)) != len(cols):
        raise ValueError("请分别指定不重叠的控制变量和排除工具")
    d = df[cols].dropna().astype(float)
    x = sm.add_constant(d[controls], has_constant="add")
    fit = IV2SLS(d[y], x, d[endog], d[instruments]).fit(cov_type="robust", debiased=debiased)
    first = sm.OLS(d[endog], pd.concat([x, d[instruments]], axis=1)).fit(cov_type="HC1")
    restriction = np.eye(len(first.params))[-len(instruments):]
    f = first.f_test(restriction)
    stat = float(fit.tstats[endog])
    result = dict(n=int(fit.nobs), coef=float(fit.params[endog]), se=float(fit.std_errors[endog]),
                  t=stat, p=float(fit.pvalues[endog]), first_F=float(f.fvalue))
    if len(instruments) > 1:
        result.update(sargan=float(fit.sargan.stat), sargan_df=int(fit.sargan.df),
                      sargan_p=float(fit.sargan.pval))
    return result


def synthetic(df, unit, time, outcome, treated, start, windows, pre, post=None, exclude=(), standardize=True):
    """windows 为 (列名,起年,止年) 列表，含端点。只使用处理前信息拟合权重。"""
    from scipy.optimize import minimize
    if isinstance(exclude,str):
        exclude = [exclude]
    if treated in exclude:
        raise ValueError("不能排除处理单位；exclude 仅填写题目明确剔除的单位")
    d = df.loc[~df[unit].isin(exclude)].copy()
    d[time] = pd.to_numeric(d[time], errors="raise")
    panel = d.pivot(index=time, columns=unit, values=outcome).sort_index()
    donors = panel.columns.drop(treated)
    if pre is None:
        pre = int(panel.index.min())
    if len(donors)<2:
        raise ValueError("供体不足，exclude 不能传供体池；不剔除时传空列表")
    if len(donors) < 2 or not windows or pre >= start:
        raise ValueError("检查供体、预测窗口及处理年份")
    features = []
    for name, lo, hi in windows:
        if hi >= start or hi < lo:
            raise ValueError("预测窗口必须在处理前")
        subset = d.loc[d[time].between(lo, hi)]
        means = subset.groupby(unit)[name].mean().reindex(panel.columns)
        scale = means.loc[donors].std(ddof=1) if standardize else 1.
        if means.isna().any() or not np.isfinite(scale) or scale <= 0:
            raise ValueError(f"{name} 缺失或供体标准差无效")
        features.append((means - means.loc[donors].mean()) / scale)
    x = pd.concat(features, axis=1)
    a, b = x.loc[donors].to_numpy().T, x.loc[treated].to_numpy()
    # 对目标作共同缩放，保持未标准化时各列原有的相对权重。
    factor = max(1., np.max(abs(a)), np.max(abs(b)))
    a, b = a/factor, b/factor
    n = len(donors)
    fit = minimize(lambda w: np.sum((a @ w - b)**2), np.full(n, 1/n),
                   jac=lambda w: 2*a.T @ (a @ w - b), method="SLSQP",
                   constraints={"type":"eq", "fun":lambda w: w.sum()-1,
                                "jac":lambda w: np.ones(n)},
                   bounds=[(0,1)]*n, options={"ftol":1e-12, "maxiter":2000})
    if not fit.success or abs(fit.x.sum()-1)>1e-7 or fit.x.min() < -1e-8:
        raise ValueError(f"合成控制未收敛 {fit.message}")
    weights = pd.Series(fit.x, index=donors)
    def gap(lo, hi):
        y = panel.reindex(range(lo, hi+1))
        if hi < lo or y.isna().any().any():
            raise ValueError("结果变量年度面板不完整")
        return y[treated] - y[donors].dot(weights)
    result = dict(weights=weights.sort_values(ascending=False).to_dict(),
                  count=int((weights > 0.01).sum()),
                  rmspe=float(np.sqrt(np.mean(gap(pre, start-1)**2))))
    if post is not None:
        if post[0] < start:
            raise ValueError("处理后区间有误")
        after = gap(*post)
        result["effect"] = float(after.mean())
        result["post_rmspe"] = float(np.sqrt(np.mean(after**2)))
        if result["rmspe"]>0:
            result["ratio"] = result["post_rmspe"]/result["rmspe"]
    return result


def portfolio(prices, weights):
    """按已排序、对齐的复权价格构建归一化净值，返回日收益口径的指标。"""
    w = np.asarray(weights, dtype=float)
    if (len(prices)<2 or not prices.index.is_monotonic_increasing or not prices.index.is_unique
            or not np.isfinite(prices.to_numpy()).all() or (prices<=0).any().any()
            or w.shape != (prices.shape[1],) or not np.isclose(w.sum(),1)):
        raise ValueError("检查时间顺序、价格和资金权重")
    hold = prices.div(prices.iloc[0]).dot(w)
    daily = (1+prices.pct_change(fill_method=None).fillna(0).dot(w)).cumprod()
    def evaluate(nav):
        r = nav.pct_change(fill_method=None).iloc[1:]
        sd = r.std(ddof=1)
        return dict(n=len(r), cumulative=float(nav.iloc[-1]-1),
                    annual=float(nav.iloc[-1]**(252/len(r))-1),
                    volatility=float(sd*np.sqrt(252)) if len(r)>1 else "未定义",
                    sharpe=float(r.mean()/sd*np.sqrt(252)) if sd>0 else "未定义",
                    drawdown=float((nav/nav.cummax()-1).min()))
    result = dict(hold=evaluate(hold), daily=evaluate(daily))
    if isinstance(prices.index, pd.DatetimeIndex):
        if prices.index.hasnans:
            raise ValueError("缺少有效日期")
        values = prices.to_numpy(dtype=float)
        for key, freq in (("monthly","M"),("weekly","W-SUN")):
            periods = prices.index.to_period(freq)
            units = w / values[0]
            nav = np.ones(len(values))
            for i in range(1,len(values)):
                nav[i] = units @ values[i]
                if i+1<len(values) and periods[i]!=periods[i+1]:
                    units = nav[i]*w/values[i]
            result[key] = evaluate(pd.Series(nav,index=prices.index))
    return result


def binary(series):
    """显式映射两类标签，保留缺失值，未知标签不静默归零。"""
    key = series.astype("string").str.strip().str.lower()
    out = key.map({"yes":1, "no":0, "y":1, "n":0, "true":1, "false":0,
                   "1":1, "0":0, "1.0":1, "0.0":0})
    if (series.notna() & out.isna()).any():
        raise ValueError("存在无法识别的二元标签")
    return out.astype(float)


def match_att(treatment, scores, outcome, k=1, caliper=None):
    """按输入行序打破并列，有放回，处理个体等权。"""
    t,p,y = (np.asarray(v,dtype=float) for v in (treatment,scores,outcome))
    if (t.ndim!=1 or t.shape!=p.shape or p.shape!=y.shape or not np.isfinite([t,p,y]).all()
            or not np.isin(t,[0,1]).all() or not ((0<=p)&(p<=1)).all()
            or not isinstance(k,int) or k<1 or (caliper is not None and caliper<0)):
        raise ValueError("请检查处理标签、倾向得分、结果和匹配参数")
    controls = np.flatnonzero(t==0)
    matched, effects = [], []
    for i in np.flatnonzero(t==1):
        dist = abs(p[controls]-p[i])
        order = np.argsort(dist,kind="stable")[:k]
        if caliper is not None:
            order = order[dist[order]<=caliper+1e-14]
        if len(order):
            ids = controls[order]
            matched.extend(ids)
            effects.append(y[i]-y[ids].mean())
    if not effects:
        raise ValueError("无有效匹配")
    return dict(matched=len(effects), unmatched=int(t.sum())-len(effects),
                avg_controls=len(matched)/len(effects), unique_controls=len(set(matched)),
                att=float(np.mean(effects)))


def annual_jones(df, cfo=False, *, standard=False, sector_min=None):
    """合并样本五变量缩尾、逐年含截距估计、替换收入变化预测。"""
    import statsmodels.api as sm
    d = df.sort_values(["firm_id","year"]).reset_index(drop=True).copy()
    if d.duplicated(["firm_id","year"]).any():
        raise ValueError("企业年度重复")
    g = d.groupby("firm_id")
    lag = g.assets.shift().where(g.year.diff().eq(1))
    lag = lag.where(lag>0)
    d["lag_assets"] = lag
    if cfo:
        accrual = d.net_income-d.cfo
    else:
        accrual = (g.current_assets.diff()-g.cash.diff()-g.current_liabilities.diff()
                   +g.short_term_debt.diff()-d.depreciation)
    d["tacc"] = accrual/lag
    d["inv_assets"] = 1/lag
    d["drev"] = g.revenue.diff()/lag
    d["ppe_scaled"] = d.ppe/lag
    cols = ["tacc","inv_assets","drev","ppe_scaled"]
    if not standard:
        d["drev_adj"] = d.drev-g.accounts_receivable.diff()/lag
        cols.append("drev_adj")
    d = d.dropna(subset=cols).copy()
    if d.empty or not np.isfinite(d[cols]).all().all():
        raise ValueError("无有效年度样本或存在非有限值")
    d[cols] = d[cols].clip(d[cols].quantile(.01),d[cols].quantile(.99),axis=1)
    fits = {}
    def estimate(sample):
        x = sm.add_constant(sample[cols[1:4]],has_constant="add")
        if len(x)<=4 or np.linalg.matrix_rank(x)<4:
            raise ValueError("Jones 回归样本不足或共线")
        return sm.OLS(sample.tacc,x).fit()

    if sector_min is not None and (sector_min < 1 or d.sector.isna().any()):
        raise ValueError("请核对行业与阈值")
    for year, sub in d.groupby("year"):
        pooled = fits[year] = estimate(sub)
        groups = [(None,sub)] if sector_min is None else sub.groupby("sector")
        for sector, group in groups:
            fit = pooled
            if sector is not None:
                if len(group)>=sector_min:
                    fit = estimate(group)
                fits[year,sector] = fit
            x = sm.add_constant(group[cols[1:4]],has_constant="add")
            if not standard:
                x = x.assign(drev=group.drev_adj)
            d.loc[group.index,"DA"] = group.tacc-fit.predict(x)
    return d, fits


def monthly_returns(prices, base=None):
    """月末对前月末。首月基期可显式指定，结果为小数。"""
    if not isinstance(prices.index,pd.DatetimeIndex) or not prices.index.is_unique:
        raise ValueError("请以唯一交易日期建立 DatetimeIndex")
    p=prices.sort_index()
    if base is not None:
        p=p.loc[pd.Timestamp(base):]
        if p.empty or p.index[0]!=pd.Timestamp(base):
            raise ValueError("指定基日没有价格")
    if p.empty or not np.isfinite(p.to_numpy()).all() or (p<=0).any().any():
        raise ValueError("月度收益需要完整正价格")
    end=p.groupby(p.index.to_period("M")).last()
    if (np.diff(end.index.asi8)!=1).any():
        raise ValueError("月份不连续")
    r=end.pct_change(fill_method=None)
    if base is not None:
        r.iloc[0]=end.iloc[0]/p.iloc[0]-1
    return r.dropna()


def cluster_ols(df, y, xs, cluster, fe=()):
    """含常数和完整固定效应的 LSDV。按聚类数减一计算双侧 p 值。"""
    import statsmodels.api as sm
    if isinstance(fe,str):
        fe=[fe]
    cols=list(dict.fromkeys([y,*xs,cluster,*fe]))
    d=df[cols].dropna()
    x=d[xs].astype(float)
    effects=pd.DataFrame({"const":1.},index=d.index)
    for name in fe:
        effects=pd.concat([effects,pd.get_dummies(d[name],prefix=name,drop_first=True,dtype=float)],axis=1)
    design=pd.concat([effects,x],axis=1)
    if d[cluster].nunique()<2 or np.linalg.matrix_rank(design)<design.shape[1]:
        raise ValueError("聚类数不足或设计矩阵共线")
    fit=sm.OLS(d[y],design).fit(cov_type="cluster",cov_kwds={
        "groups":d[cluster],"use_correction":True,"df_correction":True},use_t=True)
    ss=sm.OLS(d[y],effects).fit().ssr
    terms=["const",*xs]
    return dict(coef=fit.params[terms].to_dict(),se=fit.bse[terms].to_dict(),
                p=fit.pvalues[terms].to_dict(),t=fit.tvalues[terms].to_dict(),n=int(fit.nobs),r2=float(fit.rsquared),
                within=float(1-fit.ssr/ss))


def oaxaca(df, y, xs, group, first, second, reference):
    """两重分解，符号 first - second，解释部分用指定参照组系数。"""
    import statsmodels.api as sm
    if first==second or reference not in (first,second):
        raise ValueError("分组与参照不一致")
    d=df[[y,group,*xs]].dropna()
    a,b=(d.loc[d[group]==v] for v in [first,second])
    def regress(g):
        x=sm.add_constant(g[xs],has_constant="add")
        return x.mean(),sm.OLS(g[y],x).fit().params
    xa,ba=regress(a)
    xb,bb=regress(b)
    gap=float(a[y].mean()-b[y].mean())
    explained=float((xa-xb)@(ba if first==reference else bb))
    unexplained=float((xb if first==reference else xa)@(ba-bb))
    if not np.isclose(gap,explained+unexplained):
        raise ValueError("分解恒等式校验失败")
    return dict(n_first=len(a),n_second=len(b),gap=gap,explained=explained,
                unexplained=unexplained,share=explained/gap if abs(gap)>1e-12 else "未定义")


def quantile_lp(df, y, xs, q):
    """含截距的线性规划分位回归，Epanechnikov 核、Hall-Sheather 带宽。"""
    from scipy.optimize import linprog
    from scipy.sparse import eye, hstack
    from scipy.stats import norm
    from statsmodels.regression.quantile_regression import hall_sheather
    xs=list(xs)
    for col in list(xs):
        if col.lower() in {"const","intercept"} and (col not in df or df[col].eq(1).all()):
            xs.remove(col)
    if y in xs or len(set(xs))!=len(xs):
        raise ValueError("请移除重复解释变量或因变量")
    d=df[[y,*xs]].dropna()
    n=len(d)
    x=np.column_stack([np.ones(n),d[xs].to_numpy(float)])
    z=d[y].to_numpy(float)
    k=x.shape[1]
    if not 0<q<1 or n<=k or np.linalg.matrix_rank(x)!=k:
        raise ValueError("检查分位点、样本和设计矩阵")
    costs=np.r_[np.zeros(k),np.full(n,q),np.full(n,1-q)]
    fit=linprog(costs,A_eq=hstack([x,eye(n),-eye(n)]),b_eq=z,
                bounds=[(None,None)]*k+[(0,None)]*(2*n),method="highs")
    if not fit.success:
        raise ValueError("分位数回归未收敛")
    beta=fit.x[:k]
    residual=z-x@beta
    h=hall_sheather(n,q)
    if not h<min(q,1-q):
        raise ValueError("带宽超出分位区间")
    scale=min(np.std(z),np.ptp(np.percentile(residual,[25,75]))/1.34)
    bw=scale*(norm.ppf(q+h)-norm.ppf(q-h))
    if bw<=0:
        raise ValueError("残差带宽无效")
    density=.75*np.maximum(0,1-(residual/bw)**2).mean()/bw
    if density<=0:
        raise ValueError("零点密度估计无效")
    weights=np.where(residual>1e-9,q,1-q)**2/density**2
    bread=np.linalg.pinv(x)
    se=np.sqrt((bread**2)@weights)
    base=z-np.quantile(z,q)
    loss=np.maximum(q*base,(q-1)*base).sum()
    if loss<=0 or np.any(se<=0):
        raise ValueError("分位损失或标准误为零")
    def named(a):
        return dict(zip(["const",*xs],map(float,a)))
    return dict(n=n,coef=named(beta),se=named(se),p=named(2*norm.sf(abs(beta/se))),
                pseudo_r2=float(1-fit.fun/loss))


def propensity_stats(df, treatment, xs, outcome, mode, k=1, caliper=None, trim=None):
    """全样本无惩罚 Logit，处理组 ATT。匹配并列保持输入行序。"""
    import statsmodels.api as sm
    from sklearn.metrics import roc_auc_score
    d = df[[treatment,*xs,outcome]].dropna().reset_index(drop=True).astype(float)
    z = d[treatment]
    if set(z) != {0,1} or not np.isfinite(d).all().all():
        raise ValueError("检查处理变量两组及非有限值")
    fit = sm.Logit(z,sm.add_constant(d[xs],has_constant='add')).fit(disp=False)
    p = np.asarray(fit.predict())
    if not fit.mle_retvals['converged'] or not np.isfinite(p).all():
        raise ValueError("Logit 未收敛")
    t = z.to_numpy()==1
    y = d[outcome].to_numpy()
    a,b = p[t],p[~t]
    result = dict(N=len(d),处理数=len(a),对照数=len(b))
    if mode=='model':
        result.update(伪R2=float(fit.prsquared),AUC=float(roc_auc_score(z,p)))
    elif mode in ('distribution','support'):
        for name,v,other in [('处理',a,b),('对照',b,a)]:
            result[name+'最小']=float(v.min())
            result[name+'最大']=float(v.max())
            result[name+'均值']=float(v.mean())
            result[name+'超出对方范围数']=int(((v<other.min())|(v>other.max())).sum())
    elif mode=='ipw':
        keep = np.ones(len(d),bool) if trim is None else (p>=trim[0])&(p<=trim[1])
        treated,control = keep&t,keep&~t
        if not treated.any() or not control.any() or (p[control]>=1).any():
            raise ValueError("检查共同支撑及两组人数")
        w=p[control]/(1-p[control])
        if w.sum()<=0:
            raise ValueError("对照权重和为零")
        result=dict(删除数=int((~keep).sum()),N=int(keep.sum()),处理数=int(treated.sum()),
                    对照数=int(control.sum()),对照原权重和=float(w.sum()),
                    ATT=float(y[treated].mean()-np.average(y[control],weights=w)))
    elif mode=='match':
        result.update(match_att(z,p,y,k,caliper))
    elif mode=='balance' and k==1:
        treated,controls=np.flatnonzero(t),np.flatnonzero(~t)
        pairs=[]
        for i in treated:
            j=controls[np.argmin(abs(p[controls]-p[i]))]
            if caliper is None or abs(p[j]-p[i])<=caliper+1e-14:
                pairs.append((i,j))
        if len(pairs)<2:
            raise ValueError("匹配对不足")
        for label,(i,j) in [('匹配前',(treated,controls)),('匹配后',zip(*pairs))]:
            u,v=d.iloc[list(i)][xs],d.iloc[list(j)][xs]
            smd=(u.mean()-v.mean())/np.sqrt((u.var()+v.var())/2)
            if not np.isfinite(smd).all():
                raise ValueError("SMD 方差无效")
            result.update({label+'SMD_'+key:float(value) for key,value in smd.items()})
            result[label+'绝对值最大变量']=smd.abs().idxmax()
            result[label+'最大绝对值']=float(smd.abs().max())
    else:
        raise ValueError("不支持的倾向得分任务")
    return result
