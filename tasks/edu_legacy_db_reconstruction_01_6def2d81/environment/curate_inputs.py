import sys
from pathlib import Path

root = Path(sys.argv[1])
path = root / '01_task_description/public_output_contract.md'
text = path.read_text(encoding='utf-8')
start = text.index('## 8. Evidence used during evaluation')
end = text.index('Attach native model and generation traces', start)
text = text[:start] + '## 8. Release evidence\n\n' + text[end:]
text = text.replace('The reviewer checks the displayed operation and result against independent runs.',
                    'The displayed operations and results must be independently reproducible.')
path.write_text(text, encoding='utf-8')
path = root / '02_input_materials/database_hotfix_history.md'
text = path.read_text(encoding='utf-8').replace(
    'Every change below was really executed in MySQL; the private build\nevidence stores the exact SQL, commands and object lists.',
    'The supplied deployed snapshot records the executed MySQL structure.')
path.write_text(text, encoding='utf-8')
path = root / '02_input_materials/release_requirements_2_1.md'
text = path.read_text(encoding='utf-8').replace('match the independent oracle', 'satisfy the published policies')
path.write_text(text, encoding='utf-8')
