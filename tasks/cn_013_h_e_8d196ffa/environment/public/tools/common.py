"""Public export calculations. No target labels or private-reference dependencies."""
import csv, json, math
from collections import Counter, defaultdict
from pathlib import Path

def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def write_csv(path, fields, rows):
    with Path(path).open('w', encoding='utf-8', newline='') as f:
        w=csv.DictWriter(f, fieldnames=fields);w.writeheader();w.writerows(rows)

def load_spec(public):
    return json.loads((Path(public)/'input/specification.json').read_text())

def load_objects(public, split='target'):
    return read_csv(Path(public)/'input'/split/'objects.csv')

def read_labels(path):
    rows=read_csv(path); result={}; duplicates=[]
    for r in rows:
        key=r.get('object_id','')
        if key in result: duplicates.append(key)
        result[key]=r.get('class_code','')
    return result,duplicates

def neighbors(objects,k):
    by=defaultdict(list)
    for r in objects: by[r['image_id']].append(r)
    result={}
    for image, rr in by.items():
        for r in rr:
            x,y=float(r['x_px']),float(r['y_px'])
            ds=[((x-float(q['x_px']))**2+(y-float(q['y_px']))**2,q['object_id']) for q in rr if q['object_id']!=r['object_id']]
            result[r['object_id']]=[z[1] for z in sorted(ds)[:min(k,len(ds))]]
    return result

def summarize(objects,labels,classes,k=3):
    by=defaultdict(list)
    for r in objects: by[r['image_id']].append(r['object_id'])
    composition=[]
    for image,ids in sorted(by.items()):
        cc=Counter(labels.get(i,'__invalid__') for i in ids)
        for c in classes:
            composition.append(dict(image_id=image,class_code=c,count=cc[c],fraction=cc[c]/len(ids)))
    nn=neighbors(objects,k); counts=Counter(); denom=Counter()
    for oid,nb in nn.items():
        c=labels.get(oid,'__invalid__')
        for j in nb:
            d=labels.get(j,'__invalid__')
            if c in classes and d in classes: counts[c,d]+=1;denom[c]+=1
    mixing=[dict(center_class=c,neighbor_class=d,edge_count=counts[c,d],fraction=counts[c,d]/denom[c] if denom[c] else 0.0) for c in classes for d in classes]
    return composition,mixing,nn

def export(public,labels_path,output):
    public=Path(public);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    spec=load_spec(public);classes=[r['code'] for r in spec['classes']]
    objects=load_objects(public); labels,duplicates=read_labels(labels_path)
    ids={r['object_id'] for r in objects}
    if duplicates or set(labels)!=ids or not set(labels.values())<=set(classes):
        raise ValueError('labels must contain each provided object exactly once, with valid class_code')
    write_csv(output/'labels.csv',['object_id','class_code'],[dict(object_id=r['object_id'],class_code=labels[r['object_id']]) for r in objects])
    comp,mix,nn=summarize(objects,labels,classes,spec['knn_k'])
    write_csv(output/'composition.csv',['image_id','class_code','count','fraction'],comp)
    write_csv(output/'neighborhood.csv',['center_class','neighbor_class','edge_count','fraction'],mix)
    atlas={'coordinate_system':'native_image_pixels_xy_origin_top_left','nodes':[dict(object_id=r['object_id'],image_id=r['image_id'],x_px=float(r['x_px']),y_px=float(r['y_px']),class_code=labels[r['object_id']],neighbors=nn[r['object_id']]) for r in objects]}
    (output/'atlas.json').write_text(json.dumps(atlas,ensure_ascii=False,indent=2)+'\n')
    palette={r['code']:r['color'] for r in spec['classes']}
    image_info=read_csv(public/'input/target/images.csv')
    iw={r['image_id']:r for r in image_info}; by=defaultdict(list)
    for r in objects:by[r['image_id']].append(r)
    # Standalone vector atlas is generated for convenient review, not image recognition.
    import html,base64
    width=max(900, 190*len(classes));height=len(by)*640+70
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">','<rect width="100%" height="100%" fill="white"/>']
    for i,c in enumerate(classes):
        x=20+i*190
        svg.append(f'<circle cx="{x}" cy="20" r="5" fill="{palette[c]}"/>')
        svg.append(f'<text x="{x+10}" y="25" font-family="sans-serif" font-size="13">{html.escape(c)}</text>')
    for n,(image,rows) in enumerate(sorted(by.items())):
        sy=60+n*640; scale=min(850/float(iw[image]['width_px']),580/float(iw[image]['height_px']))
        svg.append(f'<text x="20" y="{sy}" font-family="sans-serif" font-size="18">{html.escape(image)}</text>')
        svg.append(f'<rect x="20" y="{sy+10}" width="{float(iw[image]["width_px"])*scale}" height="{float(iw[image]["height_px"])*scale}" fill="#f4f4f4"/>')
        image_data=base64.b64encode((public/'input/target/images'/(image+'.png')).read_bytes()).decode('ascii')
        svg.append(f'<image href="data:image/png;base64,{image_data}" x="20" y="{sy+10}" width="{float(iw[image]["width_px"])*scale}" height="{float(iw[image]["height_px"])*scale}" opacity="0.85"/>')
        for r in rows:
            svg.append(f'<circle cx="{20+float(r["x_px"])*scale:.3f}" cy="{sy+10+float(r["y_px"])*scale:.3f}" r="3" fill="{palette[labels[r["object_id"]]]}"><title>{html.escape(r["object_id"]+": "+labels[r["object_id"]])}</title></circle>')
    svg.append('</svg>');(output/'atlas.svg').write_text('\n'.join(svg))
    return {'objects':len(objects),'images':len(by),'classes':classes}
