"""Exercise native source representations in the managed Task environment."""

import json
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from grade_catalogue import PACKAGE_ROOT, inspect_native_images, linked_image_candidates
from native_export import export_native


def main(fixtures, destination):
    destination.mkdir(parents=True, exist_ok=True)
    evidence = destination / 'evidence'
    evidence.mkdir(exist_ok=True)
    records = []
    for mode in ('ordinary', 'master', 'inline'):
        for defect in ('none', 'wrong-page', 'wrong-link', 'missing', 'unused'):
            if mode == 'ordinary' and defect == 'unused':
                continue
            name = mode + '-' + defect
            output = destination / name
            shutil.copytree(fixtures / mode, output)
            tree = ET.parse(output / 'catalogue.sla')
            root = tree.getroot()
            document = root.find('DOCUMENT')
            handoff = json.loads((output / 'handoff.json').read_text())
            asset = handoff['skus'][0]['asset']
            obj = next(element for element in root.iter() if element.get('PFILE') == asset)
            if defect == 'wrong-link':
                obj.set('PFILE', handoff['skus'][1]['asset'])
            if defect == 'missing':
                document.remove(obj)
            pages = {int(page.get('NUM')): page for page in root.iter('PAGE')}
            if defect == 'wrong-page':
                if mode == 'master':
                    first, second = pages[0].get('MNAM'), pages[1].get('MNAM')
                    pages[0].set('MNAM', second)
                    pages[1].set('MNAM', first)
                else:
                    placed = obj if mode == 'ordinary' else next(element for element in root.iter('PAGEOBJECT')
                        if any(token.get('COBJ') == obj.get('InID') for token in element.iter('ITEXT')))
                    placed.set('OwnPage', '1')
                    for item_coordinate, page_coordinate in (('XPOS', 'PAGEXPOS'), ('YPOS', 'PAGEYPOS')):
                        placed.set(item_coordinate, str(float(placed.get(item_coordinate))
                            + float(pages[1].get(page_coordinate)) - float(pages[0].get(page_coordinate))))
            if defect == 'unused':
                if mode == 'master':
                    pages[0].set('MNAM', 'Normal')
                else:
                    for parent in root.iter():
                        for token in list(parent):
                            if token.tag == 'ITEXT' and token.get('COBJ') == obj.get('InID'):
                                parent.remove(token)
            tree.write(output / 'catalogue.sla', encoding='utf-8', xml_declaration=True)
            links, images, referenced, problems = inspect_native_images(root, output, pages, 12)
            status, exported = export_native(output, PACKAGE_ROOT / 'workspace/input',
                Path(__file__).resolve().parents[1] / 'tools', destination / (name + '-native'), links)
            locations = status['image_locations']
            with fitz.open(output / 'catalogue_press.pdf') as delivered:
                matching = linked_image_candidates(delivered[0].get_image_info(xrefs=True), locations, asset, 0, delivered[0])
            expected = defect == 'none'
            actual = bool(matching)
            record = {'case': name, 'expected_match': expected, 'actual_match': actual, 'passed': actual == expected,
                      'original_declarations': len(images), 'locations': len(locations), 'link_problems': problems,
                      'asset_locations': [item for item in locations if item['path'] == asset],
                      'cleanup': status['process_cleanup']}
            records.append(record)
            (evidence / 'results.json').write_text(json.dumps(records, indent=2))
            print(json.dumps(record), flush=True)
    assert all(record['passed'] for record in records), records


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
