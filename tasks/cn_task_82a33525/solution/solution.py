from pathlib import Path
import zipfile

import ezdxf
import openpyxl

from clarifications import apply_corrections


DRAWING_NAME = '取水口肋板交叉节点放样图.dxf'
WORKBOOK_NAME = '取水口肋板对象登记与加工交底澄清表.xlsx'
COATING_CLARIFICATION = (
    '防腐体系冲突及焊口补做；取水头结构图右下说明3及施工图设计说明（一）第六节MTEXT C24。',
    '结构图说明3：内SEBF、外SEBF*MZ熔结环氧粉末，各1000μm（1.0mm）。总说明：高分子涂料，外特加强级四油两布，干膜≥0.6mm；内普通级二底二面，干膜≥0.2mm，底漆防腐型、面漆厚浆型，材料满足饮用水适用要求；海域管道工厂预制、焊后补口同体系同厚度。两处体系与厚度冲突，分别保留，不混合叠加。',
    '本预审依据总说明为本项目钢构件的通用要求，暂列外四油两布≥0.6mm、内二底二面≥0.2mm供审查，专用结构图规定仍有效作为争议依据。暂用不等于确定事实；待原设计书面裁决后才能确定最终体系、内外分区及厚度；全图防腐标注均受此条件限制。',
    '冲突未消除，尚未收到任何书面设计确认。需原设计裁决两份原图的适用关系，提供最终体系、干膜厚度及表面分区文件，用于确定涂装与焊后补口。加工单位提供材料兼容性、工艺、膜厚检验和补口可达性方案，设计确认后据此更新图表。',
    '原设计单位书面确定最终体系、厚度、内外边界与接口要求；加工单位提供并确认产品证明、表面处理、涂装、焊后补口与膜厚检验工艺，双方责任不能替代。',
    '可进行体系比较、产品送审及补口工艺审查；设计裁决及加工工艺确认前，禁止最终选型、实际涂装或覆盖焊缝。取得所需资料并同步修订图表后再办正式加工交底和生产放行。',
)
COATING_NOTE = (
    r'防腐预审补充：取水头结构图说明3内SEBF、外SEBF*MZ熔结环氧粉末各1000μm，\P'
    r'与总说明外四油两布≥0.6mm、内二底二面≥0.2mm存在冲突，两处规定均保留。\P'
    r'本图防腐标注仅按总说明暂列供预审，须原设计书面裁决，并由加工单位提交确认工艺。\P'
    '确认前不得最终定案或涂装；全图相关说明受此条件限制，详见交底澄清“防腐体系冲突及焊口补做”。'
)


def generate(reference_path: Path, destination: Path, source_path: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(reference_path) as archive:
        for filename in (DRAWING_NAME, WORKBOOK_NAME):
            members = [
                member for member in archive.infolist()
                if not member.is_dir() and Path(member.filename).name == filename
            ]
            if len(members) != 1:
                raise ValueError(f'Expected exactly one reference deliverable: {filename}')
            (destination / filename).write_bytes(archive.read(members[0]))

    workbook = openpyxl.load_workbook(destination / WORKBOOK_NAME)
    sheet = workbook['交底澄清']
    coating_rows = [
        row[0].row for row in sheet.iter_rows()
        if str(row[0].value).startswith('防腐体系及焊口补做；')
    ]
    if len(coating_rows) != 1:
        raise ValueError('Expected one coating clarification in the reference workbook')
    for column, value in enumerate(COATING_CLARIFICATION, 1):
        sheet.cell(coating_rows[0], column, value)
    drawing = ezdxf.readfile(destination / DRAWING_NAME)
    authorization = '按相应内外体系组织工厂防腐'
    replacements = 0
    for layout in drawing.layouts:
        for entity in layout.query('MTEXT'):
            if authorization in entity.text:
                replacements += 1
                entity.text = entity.text.replace(
                    authorization, '确认前禁止内外涂装，待书面裁决后另行交底'
                )
    if not replacements:
        raise ValueError('Expected a coating authorization in the reference drawing')
    drawing.modelspace().add_mtext(
        COATING_NOTE,
        dxfattribs={'insert': (0, -7000), 'char_height': 80, 'width': 15000},
    )
    apply_corrections(workbook, drawing, source_path)
    workbook.save(destination / WORKBOOK_NAME)
    workbook.close()
    drawing.saveas(destination / DRAWING_NAME)


if __name__ == '__main__':
    generate(Path('assets/reference.zip'), Path('/home/user/output'), Path('/home/user/input/取水头结构图.dxf'))
