from inspection import deduction_score


def final_scores(result, ratings):
    scores = dict(result['scores'])
    facts = result['facts']
    critical = result['critical']
    if result['ready']:
        scores['bom'] = min(scores['bom'], 1 if ratings['bom_text'] == 5 else (0.5 if ratings['bom_text'] >= 3 else 0))
        for name in ('power', 'ground', 'sensitive_routing', 'placement', 'silkscreen', 'crystal', 'footprints', 'contact_isolation', 'test_access'):
            scores[name] = ratings[name]/5
        scores['mounting'] = min(scores['mounting'], ratings['mounting_layout']/5)
        boundary_deduction = 0 if ratings['relay_boundary'] == 5 else 0.2
        if 'requirement.md' in facts.get('missing', []) or 'requirement.md' in facts.get('file_errors', {}):
            boundary_deduction = 0
        scores['relays'] = max(0.4, scores['relays'] - boundary_deduction) if scores['relays'] else 0
        if ratings['relay_viability'] == 0:
            scores['relays'] = 0
        pin_document = facts['pin_document_available'] and not facts['pin_document_errors']
        content = 1 if ratings['document_content'] == 5 else (0.5 if ratings['document_content'] >= 2 else 0)
        scores['documents'] = max(0, content - (0 if pin_document else 0.5))
        scores['specified_design'] = min(deduction_score(facts['public_issues'] + facts['export_consistency_issues']), ratings['public_layout']/5)
        # One of the three export points is for the three required check artifacts.
        # Cap the image verdict by actual readable coverage, charging each omission once.
        screenshots = sum(facts['preparation_steps']['screenshot:'+name]['status'] == 'ok'
                          for name in ('ERC.png', 'DRC.png'))
        images = min(screenshots, 2*ratings['check_images']/5)
        scores['check_evidence'] = (int(not facts['rule_export_errors']) + images)/3
        parts = facts['export_parts']
        scores['exports'] = (parts['tel'] + parts['gerber'] + scores['check_evidence'])/3
        critical = critical or ratings['reported_clear'] == 0
    for criterion, cap in facts.get('criterion_caps_from_unavailable_steps', {}).items():
        scores[criterion] = min(scores[criterion], cap)
    return scores, critical
