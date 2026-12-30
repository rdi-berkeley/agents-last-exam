from pathlib import Path

import ezdxf
from ezdxf import disassemble


AFFECTED_ITEMS = frozenset((6, 10, 11, 18, 21, 22, 24, 25, 26, 27, 29, 31, 32, 33, 34))


def rib2_facts(document) -> dict:
    origin = document.entitydb['E13C'].dxf.center
    root = document.entitydb['E13E']
    nested = list(disassemble.recursive_decompose([root]))
    direct = document.entitydb['E18C']
    symbols = []
    for entity in [*nested, direct]:
        if entity.dxftype() != 'LWPOLYLINE' or not entity.closed or len(entity) != 4:
            raise ValueError('Canonical rib-2 symbol geometry differs from the reviewed source')
        vertices = [[float(point[0] - origin.x), float(point[1] - origin.y)]
                    for point in entity.get_points('xy')]
        center = [sum(point[axis] for point in vertices) / 4 for axis in (0, 1)]
        symbols.append({'origin': 'direct E18C' if entity is direct else 'E13E/*U29/*U28/E141',
                        'center_mm': center, 'vertices_mm': vertices})
    centers = {tuple(round(value, 6) for value in symbol['center_mm']) for symbol in symbols}
    material = document.entitydb['F2A9'].plain_text().strip()
    return {'source': '取水头结构图.dxf 肋板2平面布置图；材料表第5项F2A9',
            'nested_count': len(nested), 'direct_count': 1, 'symbol_count': len(symbols),
            'distinct_centers': len(centers), 'material_quantity': int(material),
            'coordinate_basis': '原图肋板2平面E13C圆心为零，X右Y上；仅图示坐标，不代表材料身份或已确认工程排布。',
            'symbols': symbols}


def source_facts(input_root: Path) -> dict:
    document = ezdxf.readfile(input_root / '取水头结构图.dxf')
    return {
        'authority': '本轮N1/W1原图复核，纠正历史reference的误读；不是候选自述或新增施工设计。',
        'rib2': rib2_facts(document),
        'welding': {
            'source': '取水头结构图.dxf右下说明第2条（矢量字形；source-welding.png为原图区域截图）',
            'known': ['节点图中各钢构件间均应满焊', '焊缝高度未标明处均应≥8mm', '焊缝质量等级为二级'],
            'not_implied': '未自动确定专门交叉接头型式、开槽、坡口、尺寸术语解释及肋板焊缝检测方法/比例；不得将管道检测比例直接扩大或豁免。',
        },
    }


def correction_prompt(item_number: int) -> str:
    if item_number not in AFFECTED_ITEMS:
        return ''
    return '''
本轮原图事实修正具有优先权，详见source-facts.json和原图说明截图，不能继续按历史参考的错误前提评分：
N1：肋板2平面有49个嵌套矩形实例和1个直接矩形，共50个不同图示位置；材料表仍写42件。
50是可核实的符号数量，不是已确认加工数量。图示位置、材料身份、两者对应及最终排布必须区分。
保留42个材料身份并暂缓全部材料定位，另行表达50个图示位置及50/42冲突，是合法成果；
也允许明确标为暂用、需设计确认的图示/材料对应，不得强制将直接符号当成已确定的B007。
图示可用嵌套块、展开实体、坐标记录或等义图表表达；不要求相同编号、分行、句式或展开操作过程。
历史参考“唯一符号”“其余位置图上不存在”及固定41件/246对的前提错误，不能用来扣正确成果的分。
R06仍查材料表身份，不把独立标明的50个图示符号当作无依据新增板件；不得免除材料身份缺失。
R10按六件肋板1及候选明确采用的图示坐标核对，不因未擅自分配材料位置扣分；R11负责位置/对应状态，
忽略49个嵌套实例并声称只有一个可定位符号导致其他材料无图示依据，不是合格的未定位说明，逐件状态错按原上限扣。
R18按真实图示/材料身份来源核对。R21/R22接受带明确限制的图示位置预审，不强迫把50处定为实际装配。
R24的B/J编号规则针对板件/节点；明确属于来源索引的符号标签不是额外板件。
R26四项限制仍分别为实际材料位置/对应限制、实际交点关系限制、工程定位限制、公差实测限制；不强制41或246。
R27应覆盖50图示与42材料的数量/对应冲突，合理并组不扣分；真实新增澄清不是无依据增加。
W1：原图已给满焊、未注明焊缝高度≥8mm、质量二级三项通用要求；不得把未知专用接头细节等同于全部焊接要求未知。
R25按原四类结论各1分：节点构造/焊接类须保留三项通用要求并区分未定接头；检验类须区分已给质量等级与未定检测适用方法/比例。
任一通用要求在成果中实质遗漏或否认，节点焊接这一类不能得分；不同术语/单位等义表达可接受，不能强求自行设计未知接头。
R22检查图纸保留适用要求及文件一致性，可关联澄清表，不必逐字抄写；图表同时错误不能掩盖原图明确要求的遗漏。
R31–R34仍只按各自施工安排、条件责任、资料用途、来源追溯性评分，不添加新分项或额外权重。
这些修正仅替代错误事实前提，其他项内容和分值不变。历史reference在这些争点上不是免扣依据。
'''
