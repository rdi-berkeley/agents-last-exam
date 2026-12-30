"""Build an offline image/ROI sheet; only uses public images, geometry and calibration labels."""
import html,json
from pathlib import Path
from collections import defaultdict
from common import read_csv,read_labels,load_spec
P=Path(__file__).resolve().parents[1]
spec=load_spec(P);colors={r['code']:r['color'] for r in spec['classes']}
parts=['<!doctype html><meta charset="utf-8"><title>NuCLS public review sheet</title><style>body{font:16px system-ui;margin:28px;background:#f4f5f7;color:#19232b}.field{background:white;border:1px solid #ccc;margin:18px 0;padding:18px;display:inline-block;vertical-align:top;max-width:720px}svg{width:600px;max-width:94vw;height:auto}.box{fill:transparent;stroke-width:0.6}.box:hover{stroke-width:2;fill:#ffff0018}h2{font-size:20px}.note{max-width:900px}</style><h1>核实例复核图册</h1><p class="note">保持RGB原始内容；框只用于给定对象定位。将鼠标停在框上可见object_id。目标框无类别信息；校准框可显示已知类别。像素坐标以图像左上角为原点。</p>']
for split in ['target','calibration']:
    parts.append('<h2>'+split+'</h2>');by=defaultdict(list)
    for r in read_csv(P/'input'/split/'objects.csv'):by[r['image_id']].append(r)
    labels=read_labels(P/'input'/split/'labels.csv')[0] if split=='calibration' else {}
    for info in read_csv(P/'input'/split/'images.csv'):
        iid=info['image_id'];w=int(info['width_px']);h=int(info['height_px'])
        parts.append(f'<section class="field"><h2>{iid} · {len(by[iid])} provided objects</h2><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}"><image href="input/{split}/images/{iid}.png" x="0" y="0" width="{w}" height="{h}"/>')
        for r in by[iid]:
            c=labels.get(r['object_id']);color=colors.get(c,'#ffe000');title=r['object_id']+(' · '+c if c else '')
            x,y,x1,y1=[float(r[k]) for k in ['xmin_px','ymin_px','xmax_px','ymax_px']]
            parts.append(f'<rect class="box" x="{x}" y="{y}" width="{x1-x}" height="{y1-y}" stroke="{color}"><title>{html.escape(title)}</title></rect>')
        parts.append('</svg></section>')
(P/'review.html').write_text('\n'.join(parts))
print(P/'review.html')
