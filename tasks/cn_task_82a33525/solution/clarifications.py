from copy import copy
import math
from pathlib import Path

import ezdxf


WELD_REQUIREMENTS = '原图右下说明2：节点图中各钢构件间均应满焊；焊缝高度未标明处均应≥8mm；焊缝质量等级为二级。'
WELD_LIMITS = '以上为已给通用要求，不等于交叉节点型式、槽口、坡口、组焊顺序及检测适用方法/比例已确定；未签认专用接头与工艺前不得正式组焊或检验放行。'


def paragraphs(text: str, width: int) -> str:
    return r'\P'.join(text[start:start + width] for start in range(0, len(text), width))


def source_symbols(source_path: Path) -> list[dict]:
    source = ezdxf.readfile(source_path)
    root = source.entitydb['E13E']
    origin = source.entitydb['E13C'].dxf.center
    polygons = []
    for nested in root.block().query('INSERT'):
        for original in nested.block().query('LWPOLYLINE'):
            polygon = original.copy()
            polygon.transform(nested.matrix44())
            polygon.transform(root.matrix44())
            polygons.append((f'E13E/{nested.dxf.handle}/{original.dxf.handle}', polygon))
    polygons.append(('E18C', source.entitydb['E18C']))
    result = []
    for index, (location, polygon) in enumerate(polygons, 1):
        vertices = [(float(point[0] - origin.x), float(point[1] - origin.y))
                    for point in polygon.get_points('xy')]
        center = tuple(sum(point[axis] for point in vertices) / len(vertices) for axis in (0, 1))
        result.append({'label': f'S{index:02d}', 'location': location, 'vertices': vertices, 'center': center})
    return result


def replace_row(sheet, prefix: str, values) -> None:
    rows = [row[0].row for row in sheet.iter_rows() if str(row[0].value).startswith(prefix)]
    if len(rows) != 1:
        raise ValueError(f'Expected one clarification: {prefix}')
    for column, value in enumerate(values, 1):
        sheet.cell(rows[0], column, value)


def apply_corrections(workbook, drawing, source_path: Path) -> None:
    symbols = source_symbols(source_path)
    if len(symbols) != 50:
        raise ValueError('Reviewed canonical drawing must contain 50 rib-2 graphical symbols')
    summary = '肋板2平面E13E引用*U29，内含49个*U28矩形实例，另有直接矩形E18C，共50个不同图示位置；材料表第5项F2A9写42件。'
    distinction = '图示符号不等于已确认材料身份。50与42的数量及对应关系冲突尚未消除；不任选42个位置、不把50定为最终加工数量。'
    status = 'B007—B048保留42个材料身份，全部材料位置/方位及其与图示符号的对应待原设计签认；X/Y留空不是原图没有图示位置。'
    register = workbook['对象登记']
    clarification = workbook['交底澄清']
    for row in register.iter_rows(min_row=2):
        if row[2].value != '肋板2':
            continue
        identifier = str(row[0].value)
        row[3].value = None
        row[4].value = None
        row[8].value = '材料表第5项身份；肋板2平面50个符号位置见S01—S50来源索引，尚无签认的逐件对应。'
        row[9].value = summary + distinction + '本材料身份位置留空；详图360×250、厚20，平面环带宽200、材料200×20及约360均保留，方向待确认；长度坐标100仅为环带中点暂用，局部高度250按详图。'
        prefix = 'B007代表件中心定位' if identifier == 'B007' else f'{identifier}位置；'
        replace_row(clarification, prefix, (
            f'{identifier}材料身份与图示位置；取水头结构图.dxf肋板2平面E13E/*U29、E18C及材料表第5项',
            summary,
            distinction + '本行只登记材料身份，不选定最终位置；图示各位置可单独核查，见来源索引。长度坐标100.0为200环带中点暂用口径；局部高度250.0取详图。',
            status,
            '原设计单位裁决数量、符号/材料逐件对应及真实排布和交接关系；加工单位核对材料清单、可制造性及定位方案。',
            '可复核50处图示和42件材料清单；签认数量与对应关系前，不进行肋板2正式位置放样、下料或组焊。',
        ))
    replace_row(clarification, '交点完整性；', (
        '交点完整性；取水头结构图.dxf肋板1、肋板2平面及材料表第5项',
        '肋板1六条中轴线有九个已知交点。肋板2有50个图示位置与42件材料身份，不能据图示数量直接确定实际交叉节点。',
        '仅J001—J009作为已有明确板件对应的节点登记；肋板2实际交点关系须随材料/符号对应、最终排布及两视图方向关系确认后核算。',
        '图示位置可读，实际材料排布与交接关系未定；不能把未定关系当作零交点，也不沿用一个代表符号加41件未知的假设。',
        '原设计提供签认的42/50数量裁决、逐件排布和交接关系；加工单位据此重新核算并登记实际节点。',
        '只对J001—J009作位置预审；肋板2关联节点在排布和接头确认前不得正式开槽、定位焊或组焊。',
    ))
    replace_row(clarification, '节点构造及焊接；', (
        '节点构造及焊接；取水头结构图.dxf右下说明2、肋板平面/详图及相关剖面',
        WELD_REQUIREMENTS + '图示交点可核，专门交叉接头的槽口、坡口、错层及组焊细节未给定。',
        '已给满焊、未注明高度≥8mm和二级质量要求必须保留。通用节点仅表达交叉关系；不将8mm擅译为新接头焊脚或有效厚度，不据此自行定案。',
        WELD_LIMITS + '需要原设计接头详图和尺寸口径、加工焊接工艺及可达性审查。',
        '原设计明确专门接头构造、通用要求的节点落实及检验适用性；加工单位提交焊接工艺、评定、组装顺序和变形控制方案。',
        '可按已给通用要求审查方案；接头详图、工艺和检验适用性签认前，不开槽、不正式组焊，不把已给通用要求作为生产放行。',
    ))
    replace_row(clarification, '焊缝检验适用范围；', (
        '焊缝检验适用范围；取水头结构图.dxf右下说明2及施工图设计说明（一）第七节/规范清单',
        '结构图已给钢构件焊缝二级质量。总说明另写海域段焊缝100%超声波探伤、30%X射线抽检、质量不低于Ⅱ级，列GB 50205—2020。',
        '二级质量要求已知，不得称全部等级未知；管道探伤比例保留其来源范围，不直接套用全部肋板交叉接头，也不自行豁免。',
        '仍需明确本组接头类别、检测方法/比例适用性及验收规则；这些未知细节不撤销结构图通用焊接要求。',
        '原设计明确肋板接头检测适用范围、方法和比例；加工单位及检测单位提出可达性、检验计划和返修复检程序。',
        '确认前不按管道百分比或仅外观检查自行放行肋板焊缝；保持二级要求，待接头和检验口径签认后执行。',
    ))
    replace_row(clarification, '图面可检索内容范围；', (
        '原图信息形式及范围；取水头结构图.dxf肋板2平面嵌套图块、右下说明矢量字形',
        '图块嵌套不代表图示位置不存在；右下说明2已可核实满焊、未注明高度≥8mm和二级要求。',
        '按原图完整图形及说明保留可核实事实；不因普通文字检索缺失而宣称这些要求未提供。',
        '数量/对应、方向、专门接头与检测适用性的限制分别保留在相关条目；未据嵌入图像猜造新事实。',
        '原设计确认争议的适用关系及受控补充资料；加工单位按签认版本核对图表完整性。',
        '本成果用于预审；未闭合事项不得据可读的通用要求擅自放行。',
    ))
    clarification.append((
        '肋板2图示位置来源索引；取水头结构图.dxf E13E/*U29/*U28及E18C',
        summary + '下列S01—S50逐行记录图示圆心为零、X右Y上、mm的来源位置，非材料定位。',
        'S01—S50为图示索引，不是B板件身份；源图变换后坐标按0.1mm表达，图中独立视图排版中心为(12500,5000)，不可当作工程坐标。',
        distinction + status,
        '原设计裁决符号与材料对应及两个局部平面方向；加工单位复核签认后的材料标识与工装定位。',
        '可逐符号复核图示；不得据本索引增加材料数量或直接加工。',
    ))
    for symbol in symbols:
        clarification.append((
            f"{symbol['label']}图示符号（不是材料板件）；取水头结构图.dxf {symbol['location']}",
            f"图示局部中心X={symbol['center'][0]:.1f}mm，Y={symbol['center'][1]:.1f}mm；来源为实际变换后的闭合矩形。",
            '只按原图保留图示位置；S索引不对应任何已确认B件号，不代表最终加工数量。',
            '50图示/42材料冲突下，实际材料对应及最终位置待签认；图中排版平移量不得当工程坐标。',
            '原设计确认材料对应及排布；加工单位复核签认件号和工装位置。',
            '仅图示复核，禁止据本索引直接下料、定位或组焊。',
        ))
    for row_number in range(70, clarification.max_row + 1):
        for cell in clarification[row_number]:
            cell._style = copy(clarification.cell(69, cell.column)._style)
        clarification.row_dimensions[row_number].height = 120
    replacement_text = {
        'B007*': 'S50*',
        '圖示代表件': '来源符号示意，材料未对应',
        '肋板2详图；图示代表件B007；B008-B048未定位': '肋板2详图；材料对应待确认',
        '肋板2：材料表42件；仅B007为原图可指认代表位置；B008-B048不绘方位': '肋板2：图示50处与材料42件冲突；B007—B048实际对应及排布待确认',
    }
    for layout in drawing.layouts:
        for entity in layout.query('TEXT MTEXT'):
            text = entity.plain_text()
            replacement = replacement_text.get(text)
            if text.startswith('B008—B048（41件）保留身份'):
                replacement = ('B007—B048保留42个材料身份，全部实际位置待签认。\n'
                               '原图49个嵌套矩形及1个直接矩形，共50个图示位置，与材料42件存在数量/对应冲突。\n'
                               'S01—S50只是图示索引，来源坐标见澄清表；模型空间右侧另示完整图示平面。\n'
                               'J001—J009为六件肋板1已知交点；肋板2的实际交点须随签认排布复核，不认定为零。\n'
                               '原图满焊、未注明焊缝高度≥8mm、质量二级要求保留；专门接头/检测适用细节待确认。\n'
                               '模型坐标mm、显示0.1mm仅为表达精度；见配套对象登记和交底澄清。')
            if replacement is not None:
                if entity.dxftype() == 'MTEXT':
                    entity.text = replacement.replace('\n', r'\P')
                else:
                    entity.dxf.text = replacement
    model = drawing.modelspace()
    offset = 12500
    vertical_offset = 5000
    for radius in (1100, 1300):
        model.add_circle((offset, vertical_offset), radius)
    for symbol in symbols:
        model.add_lwpolyline([(horizontal + offset, vertical + vertical_offset) for horizontal, vertical in symbol['vertices']], close=True)
        horizontal, vertical = symbol['center']
        angle = math.atan2(vertical, horizontal)
        model.add_text(symbol['label'], dxfattribs={'height': 28, 'insert': (offset + 1370 * math.cos(angle), vertical_offset + 1370 * math.sin(angle))})
    model.add_mtext('肋板2原图符号位置复核（非已确认装配）', dxfattribs={'insert': (11000, 6800), 'char_height': 70, 'width': 3300})
    model.add_mtext(paragraphs(summary + distinction + '源圆心为图示局部零点；本视图排版平移(12500,5000)mm，实际材料定位另待设计确认。见交底澄清来源索引。', 60),
                    dxfattribs={'insert': (11000, 3300), 'char_height': 45, 'width': 3300})
    model.add_mtext(paragraphs(WELD_REQUIREMENTS + WELD_LIMITS + '详见交底澄清“节点构造及焊接”“焊缝检验适用范围”。', 70),
                    dxfattribs={'insert': (0, -8100), 'char_height': 80, 'width': 15000})
    paper = drawing.layouts.new('图示来源复核')
    paper.page_setup(size=(420, 297), margins=(10, 10, 10, 10))
    paper.add_lwpolyline([(0, 0), (420, 0), (420, 297), (0, 297)], close=True)
    paper.add_viewport(center=(145, 150), size=(270, 260),
                       view_center_point=(offset, vertical_offset), view_height=3300)
    paper.add_mtext('原图符号复核 / 加工预审 / 非生产放行',
                    dxfattribs={'insert': (12, 287), 'char_height': 4, 'width': 390})
    paper.add_mtext(paragraphs(summary + distinction + 'S索引不是B板件号，实际材料对应和两个局部视图的方向关系待原设计确认。模型按1:1毫米绘制；本页视窗仅作排版缩放，来源坐标见配套表。', 30),
                    dxfattribs={'insert': (290, 260), 'char_height': 3, 'width': 118})
    paper.add_mtext(paragraphs(WELD_REQUIREMENTS + WELD_LIMITS, 30),
                    dxfattribs={'insert': (290, 150), 'char_height': 3, 'width': 118})
