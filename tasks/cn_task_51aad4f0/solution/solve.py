from pathlib import Path

import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext, layout, pymupdf
from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration
from ezdxf.math import BoundingBox2d


def build(output: Path, reference: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    document = ezdxf.readfile(reference)
    model = document.modelspace()
    maximum_deviation = 0.0
    vertex_count = 0
    for spline in list(model.query('SPLINE')):
        samples = list(spline.construction_tool().approximate(40000))
        vertices = samples[::2]
        for index in range(1, len(samples) - 1, 2):
            midpoint = (samples[index - 1] + samples[index + 1]) * 0.5
            maximum_deviation = max(maximum_deviation, midpoint.distance(samples[index]))
        attributes = {key: spline.dxf.get(key) for key in ('layer', 'color', 'true_color', 'lineweight', 'linetype') if spline.dxf.hasattr(key)}
        replacement = model.add_polyline3d(vertices, dxfattribs=attributes)
        if spline.xdata:
            for application in spline.xdata.data:
                replacement.set_xdata(application, spline.get_xdata(application))
        model.delete_entity(spline)
        vertex_count += len(vertices)
    if maximum_deviation > 0.05:
        raise ValueError('Dense editable curve approximation exceeds the geometric tolerance')
    sheet = document.layouts.get('A0横向')
    for entity in sheet.query('TEXT'):
        if entity.dxf.text.startswith('坐标原点O'):
            entity.dxf.text += ' Y为相对管轴的高度，不是现场绝对标高。'
    document.styles.get('CJK_SONGTI').dxf.font = 'NotoSerifCJK-Regular.ttc'
    document.saveas(output / '混凝土顶管钢筋笼加工交底图.dxf')
    backend = pymupdf.PyMuPdfBackend()
    config = Configuration(background_policy=BackgroundPolicy.WHITE)
    Frontend(RenderContext(document), backend, config=config).draw_layout(sheet)
    pdf = backend.get_pdf_bytes(
        layout.Page(1189, 841),
        settings=layout.Settings(fit_page=False),
        render_box=BoundingBox2d([(0, 0), (1189, 841)]),
    )
    (output / '混凝土顶管钢筋笼加工交底图.pdf').write_bytes(pdf)
    return {'helix_vertices': vertex_count, 'max_midpoint_deviation_mm': maximum_deviation}


if __name__ == '__main__':
    build(Path('/home/user/output'), Path('assets/reference.dxf'))
