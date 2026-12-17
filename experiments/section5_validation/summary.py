"""Recompute LSR agreement from public item labels and report FPR counts."""
import csv
import json
from pathlib import Path


def lsr_tables(path, methods):
    tables = {
        scope: {method: [0, 0, 0, 0] for method in methods}
        for scope in ("all", "sensitivity")
    }
    seen = set()
    with path.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            item = row["i"]
            method = row["method"]
            judge, review, agree, in_a = (
                int(row[field]) for field in ("judge", "AI_LSR", "agree", "in_A")
            )
            if not item or item in seen or method not in tables["all"]:
                raise ValueError(f"Invalid item ID or method: {item!r}, {method!r}")
            if {judge, review, agree, in_a} - {0, 1} or agree != (judge == review):
                raise ValueError(f"Invalid or inconsistent labels for item {item!r}")
            seen.add(item)
            cell = 2 * judge + review
            tables["all"][method][cell] += 1
            if in_a:
                tables["sensitivity"][method][cell] += 1
    return tables


def compare(data, labels_path):
    if not __debug__:
        raise RuntimeError('Run without -O')
    lsr = lsr_tables(labels_path, data['lsr']['all'])
    if lsr != data['lsr']:
        raise ValueError("Public LSR labels do not match aggregate.json")
    for r,(q,fp) in zip(data['fpr'],[(.99,24),(.95,130)],strict=True):
        assert (r['quantile'],r['evaluation_fp'],r['evaluation_n'])==(q,fp,2500)
        assert fp/2500==r['fpr']
        print('FPR',q,format(fp/2500,'.2%'))
    for key,ref in [('all',[10,0,7,13]),('sensitivity',[2,0,6,13])]:
        tables=lsr[key]
        assert len(tables)==5 and all(len(v)==4 and all(type(x)==int and x>=0 for x in v) for v in tables.values())
        if key=='all':
            assert all(sum(v)==6 for v in tables.values())
        else:
            assert all(x<=y for name,v in tables.items() for x,y in zip(v,data['lsr']['all'][name]))
        cells=list(map(sum,zip(*tables.values())))
        assert cells==ref
        a,b,c,d=cells
        n=sum(cells)
        observed=(a+d)/n
        expected=((a+b)*(a+c)+(c+d)*(b+d))/n**2
        print(key, f'{a+d}/{n}', f'{observed:.2%}', f'kappa={(observed-expected)/(1-expected):.4f}')

if __name__=='__main__':
    directory = Path(__file__).parent
    compare(
        json.loads((directory / "aggregate.json").read_text(encoding="utf-8")),
        directory / "lsr_items_anonymized.csv",
    )
