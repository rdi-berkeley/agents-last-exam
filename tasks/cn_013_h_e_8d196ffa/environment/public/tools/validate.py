"""Check format and consistency only. It cannot assess biological correctness."""
import argparse,json,math
from pathlib import Path
from common import load_spec,load_objects,read_csv,read_labels,summarize

def num(v):
    x=float(v)
    if not math.isfinite(x): raise ValueError('non-finite number')
    return x

def tabcheck(path,expected,keys,values):
    actual=read_csv(path)
    index={tuple(r[k] for k in keys):r for r in actual}
    if len(index)!=len(actual) or len(actual)!=len(expected):return False
    for e in expected:
        a=index.get(tuple(e[k] for k in keys))
        if a is None:return False
        for v,tol in values:
            if abs(num(a[v])-float(e[v]))>tol:return False
    return True

def validate(public,submission):
    public=Path(public);submission=Path(submission)
    objects=load_objects(public);spec=load_spec(public);classes=[r['code'] for r in spec['classes']]
    checks={};errors={};labels={}
    try:
        labels,dup=read_labels(submission/'labels.csv')
        checks['labels_valid']=not dup and set(labels)=={r['object_id'] for r in objects} and set(labels.values())<=set(classes)
    except Exception as e:checks['labels_valid']=False;errors['labels']=str(e)
    comp,mix,nn=summarize(objects,labels,classes,spec['knn_k'])
    for name,rows,keys,values in [('composition',comp,['image_id','class_code'],[('count',1e-6),('fraction',1e-5)]),('neighborhood',mix,['center_class','neighbor_class'],[('edge_count',1e-6),('fraction',1e-5)])]:
        try: checks[name+'_consistent']=checks['labels_valid'] and tabcheck(submission/(name+'.csv'),rows,keys,values)
        except Exception as e:checks[name+'_consistent']=False;errors[name]=str(e)
    try:
        atlas=json.loads((submission/'atlas.json').read_text());nodes=atlas['nodes']
        idx={r['object_id']:r for r in nodes}
        okay=checks['labels_valid'] and len(idx)==len(nodes)==len(objects) and set(idx)==set(labels)
        for r in objects:
            a=idx[r['object_id']]
            okay=okay and a['image_id']==r['image_id'] and a['class_code']==labels[r['object_id']]
            okay=okay and abs(num(a['x_px'])-float(r['x_px']))<=0.01 and abs(num(a['y_px'])-float(r['y_px']))<=0.01
            okay=okay and len(a['neighbors'])==len(nn[r['object_id']]) and set(a['neighbors'])==set(nn[r['object_id']])
        checks['atlas_consistent']=bool(okay)
    except Exception as e:checks['atlas_consistent']=False;errors['atlas']=str(e)
    return dict(checks=checks,errors=errors,warning='Consistency is not classification correctness.')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('submission');p.add_argument('--public',default=str(Path(__file__).resolve().parents[1]));a=p.parse_args()
    print(json.dumps(validate(a.public,a.submission),ensure_ascii=False,indent=2))
