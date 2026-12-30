"""Offline validation of the synthetic dataset, question mapping and numeric grading."""
from pathlib import Path
import pandas as pd
import jobs
import chain

def main():
    folder = Path(__file__).resolve().parent / "example"
    _, questions, answers = jobs.split(jobs.load(folder/"questions.md"), jobs.load(folder/"answers.md"))
    df = pd.read_csv(folder/"prices.csv", index_col="date")
    assert len(df) == 121 and df.index.is_unique and df.index.is_monotonic_increasing
    assert df.notna().all().all() and (df > 0).all().all()
    r = df.pct_change().dropna()
    y, x = r.close, r.benchmark
    values = [df.close.iloc[-1]/df.close.iloc[0]-1, y.mean(), y.std()*252**0.5,
              (1-df.close/df.close.cummax()).max(), (y > x).mean(), y.cov(x)/x.var()]
    assert len(questions) == len(values)
    for i, (q, v) in enumerate(zip(questions, values), 1):
        key = q["qid"]
        result = f"{v:.2%}" if i < 6 else f"{v:.4f}"
        assert chain.numeric_grade(result, answers[key])["score"] == 10, key
        assert chain.numeric_grade("999%" if i < 6 else "999", answers[key])["score"] == 0
        print(key, result, "OK")

if __name__ == "__main__":
    main()
