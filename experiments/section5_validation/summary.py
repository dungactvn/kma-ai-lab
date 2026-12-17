"""Recompute descriptive statistics from aggregates only."""
from pathlib import Path
import json

def compare(data):
    if not __debug__:
        raise RuntimeError('Run without -O')
    for r,(q,fp) in zip(data['fpr'],[(.99,24),(.95,130)],strict=True):
        assert (r['quantile'],r['evaluation_fp'],r['evaluation_n'])==(q,fp,2500)
        assert fp/2500==r['fpr']
        print('FPR',q,format(fp/2500,'.2%'))
    for key,ref in [('all',[10,0,7,13]),('sensitivity',[2,0,6,13])]:
        tables=data['lsr'][key]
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
    compare(json.loads(Path(__file__).with_name('aggregate.json').read_text(encoding='utf8')))
