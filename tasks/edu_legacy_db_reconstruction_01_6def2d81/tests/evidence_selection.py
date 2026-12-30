from collections import Counter, defaultdict
from hashlib import sha256
import json
import re

from evidence import encoded


ITEM_TERMS = {
    'A': 'delivery release open check model execution deploy upgrade install 操作 交付 检查 发布',
    'B': 'legacy conceptual physical drift hotfix reconciliation source compare discrepancy 三方 差异 概念 物理 来源',
    'C': 'entity relationship cardinality inheritance identifier key constraint view type 实体 关系 继承 标识 约束',
    'D1': 'lineage continuation identity guid mapping baseline source target preserve 延续 映射 标识 原始',
    'D2': 'propagat increment generat merge update conceptual physical source target 映射 增量 生成 合并 更新 概念 物理',
    'D3': 'generat ddl mysql deploy install schema check type 生成 建库 检查 类型',
    'D4': 'retention continuity migration upgrade data loss count 保留 连续 升级 迁移 数据',
    'D5': 'maintenance propagat regenerat deliverynote additive nullable retain preserve 维护 传播 再生 增列 保留',
    'E': 'history temporal effective occurred recorded title affiliation substitution 历史 时间 职称 归属 替代',
    'F': 'source event migration snapshot reconciliation checkpoint quarantine recovery replay 来源 事件 迁移 快照 隔离 恢复',
    'G': 'grade weight approval graduation allocation plan gpa credit 成绩 权重 审批 毕业 学分',
    'H': 'concurr lock transaction request idempotent retry deadlock authoriz permission rollback 并发 锁 事务 幂等 重试 权限 回滚',
    'I': 'legacy regression equivalent route path compatibility parity 回归 等价 路径 兼容',
    'EXECUTION': 'python bash mysql command entry function environment execute install generat deploy upgrade grant account 命令 执行 生成 部署 升级 授权',
}
NEGATIVE = ('fail', 'error', 'mismatch', 'inconsistent', 'contradict', 'unsupported', 'reject',
            'conflict', 'unresolved', 'missing', 'not ', '失败', '错误', '矛盾', '冲突', '缺失', '不支持')
GUID = re.compile(r'(?i)[{]?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}[}]?')


def values(value):
    if isinstance(value, dict):
        return [text for child in value.values() for text in values(child)]
    if isinstance(value, (list, tuple)):
        return [text for child in value for text in values(child)]
    return [str(value)]


def content_text(record):
    return '\n'.join(sorted(values(record.get('value', record)) + values(record.get('context', [])))).lower()


def content_identity(record):
    return sha256(content_text(record).encode()).hexdigest()


def relevance(record, item):
    return text_relevance(content_text(record), item)


def text_relevance(text, item):
    terms = ITEM_TERMS.get(item, ITEM_TERMS.get(item[:1], ''))
    matches = sum(term in text for term in terms.split())
    return (bool(matches), bool(matches) and any(term in text for term in NEGATIVE), matches)


def select_records(records, item, budget=100000, limit=96):
    groups = defaultdict(list)
    eligible = [record for record in records if record.get('node_kind') not in {'array', 'object', 'schema'}]
    texts = {id(record): content_text(record) for record in eligible}
    identities = {key: sha256(text.encode()).hexdigest() for key, text in texts.items()}
    rankings = {key: text_relevance(text, item) for key, text in texts.items()}
    for record in eligible:
        text = GUID.sub('<guid>', texts[id(record)])
        groups[sha256(text.encode()).hexdigest()].append(record)
    ordered_groups = sorted(groups.values(), key=lambda group: (*(-int(part) for part in max(rankings[id(row)] for row in group)),
                                                               min(identities[id(row)] for row in group)))
    candidates = []
    for group in ordered_groups:
        ordered = sorted(group, key=lambda row: identities[id(row)])
        representative = dict(ordered[0])
        if len(group) > 1:
            representative['selection_group'] = {'records': len(group), 'meaning': 'Same scalar-content pattern after GUID normalization; numeric values remain distinct; not a correctness finding.'}
        candidates.append(representative)
    selected = []
    used = 0
    for record in candidates:
        size = len(json.dumps(record, ensure_ascii=True).encode())
        if size > budget // 3:
            record = compact_value(record, item, 8, 1400)
            size = len(json.dumps(record, ensure_ascii=True).encode())
        if len(selected) < limit and used + size <= budget:
            selected.append(record)
            used += size
    return {'records': selected, 'selection': {
        'policy': 'Condition-relevant scalar content, contradictions, distinct content patterns, then content hash. '
                  'No source filename, private column label or row position determines rank. '
                  'Repeated GUID patterns use one representative with an exact count; numeric boundaries remain distinct. '
                  'Omitted records are not absent deliverables or failed conditions.',
        'item': item, 'total_records': len(records), 'content_patterns': len(groups),
        'structural_container_records': len(records) - len(eligible),
        'selected_records': len(selected), 'unselected_records': len(records) - len(selected),
        'selected_serialized_bytes': used, 'byte_budget': budget}}


def expand_evidence(value):
    definitions = value.get('definitions', {}) if isinstance(value, dict) else {}

    def resolve(node):
        if isinstance(node, list):
            return [resolve(child) for child in node]
        if not isinstance(node, dict):
            return node
        if '$evidence_ref' in node:
            return resolve(definitions[node['$evidence_ref']])
        if '$evidence_object' in node:
            return {'$report_object': [[key, resolve(child)] for key, child in node['$evidence_object']]}
        return {key: resolve(child) for key, child in node.items()}

    def expand(node):
        if isinstance(node, list):
            return [expand(child) for child in node]
        if not isinstance(node, dict):
            return node
        for escape in ('$evidence_object', '$report_object'):
            if escape in node:
                return {key: expand(child) for key, child in node[escape]}
        if '$fields' in node:
            return [dict(expand(node['$constants']), **dict(zip(node['$fields'], expand(row)))) for row in node['$rows']]
        if '$groups' in node:
            rows = [None] * node['$length']
            for group in node['$groups']:
                for position, row in zip(group['positions'], expand(group)):
                    rows[position] = row
            return rows
        return {key: expand(child) for key, child in node.items()}

    root = value['evidence'] if definitions or isinstance(value, dict) and 'encoding' in value and 'evidence' in value else value
    return expand(resolve(root))


def compact_value(value, item, count=24, text_limit=3000, depth=0):
    if isinstance(value, str) and len(value) > text_limit:
        blocks = re.split(r'\n\s*\n|(?<=[.;。；])\s+', value)
        blocks = [block[start:start + text_limit] for block in blocks for start in range(0, len(block), text_limit)]
        ranked = sorted(blocks, key=lambda block: (*(-int(part) for part in relevance({'value': block}, item)), sha256(block.encode()).hexdigest()))
        selected = []
        for block in ranked:
            if sum(map(len, selected)) + len(block) <= text_limit:
                selected.append(block)
        return {'selected_text': selected,
                'source_characters': len(value), 'source_sha256': sha256(value.encode()).hexdigest(),
                'selection': 'Content-ranked text blocks; selection is not the complete source.'}
    if isinstance(value, (dict, list)) and depth >= 16:
        return {'selection_depth_limit': True, 'members': len(value), 'sha256': sha256(encoded(value).encode()).hexdigest()}
    if isinstance(value, dict):
        keys = list(value)
        limit = max(16, count * 4)
        if len(keys) > limit:
            keys = sorted(keys, key=lambda key: (*(-int(part) for part in relevance({'value': value[key]}, item)),
                                                content_identity({'value': value[key]})))[:limit]
        result = {key: compact_value(value[key], item, count, text_limit, depth + 1) for key in keys}
        if len(keys) != len(value):
            result['$selection'] = {'total_fields': len(value), 'selected_fields': len(keys), 'policy': 'Value relevance and content-hash diversity, not column labels; omitted fields are not absent.'}
        return result
    if isinstance(value, list):
        rows = value
        if len(rows) > count:
            ranked = sorted(rows, key=lambda row: (*(-int(part) for part in relevance({'value': row}, item)),
                                                 content_identity({'value': row})))
            chosen = ranked[:count]
            return {'$selected_rows': [compact_value(row, item, count, text_limit, depth + 1) for row in chosen],
                    '$selection': {'total_rows': len(rows), 'selected_rows': len(chosen),
                                   'sha256': sha256(encoded(value).encode()).hexdigest(),
                                   'policy': 'Condition relevance, contradictions, content hash; omitted rows are not failures.'}}
        return [compact_value(row, item, count, text_limit, depth + 1) for row in rows]
    return value


def continuation_summary(value):
    proposals = value.get('proposals', [])
    invalid = [row for row in proposals if not row.get('kind_matches')]
    examples = select_records([{'value': {key: row.get(key) for key in
                                ('sourceGUID', 'targetGUID', 'source_kind', 'target_kind', 'kind_matches')},
                                'source_record': row} for row in proposals], 'D1', 12000, 8)['records']
    return {'checked_rows': len(proposals), 'verified_endpoint_pairs': value.get('verified_endpoint_pairs', 0),
            'source_kinds': dict(Counter(row.get('source_kind') for row in proposals)),
            'invalid_kind_count': len(invalid), 'invalid_examples': sorted(invalid, key=lambda row: (row['sourceGUID'], row['targetGUID']))[:8],
            'unresolved_count': len(value.get('unresolved_records', [])),
            'unresolved_examples': sorted(value.get('unresolved_records', []), key=lambda row:
                                         encoded([row.get('source_ids'), row.get('target_ids'), row.get('unknown_ids')]))[:8],
            'examples': [row['source_record'] for row in examples],
            'policy': 'All normalized report records checked for native endpoints and kinds. Counts are complete; examples are content-selected. '
                      'Interpret mapping direction using the cited records and reports, not column spelling.'}
