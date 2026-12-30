from pathlib import Path
from xml.etree import ElementTree

path = Path('/home/user/input/start.itksnap')
tree = ElementTree.parse(path)
root = tree.getroot()
root.find("entry[@key='SaveLocation']").set('value', str(path.parent))
for entry in root.findall(".//entry[@key='AbsolutePath']"):
    entry.set('value', str(path.parent / entry.get('value').split('/')[-1]))
tree.write(path, encoding='utf-8', xml_declaration=True)
