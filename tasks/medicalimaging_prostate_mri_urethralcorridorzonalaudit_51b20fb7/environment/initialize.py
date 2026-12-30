from pathlib import Path
from xml.etree import ElementTree

home = Path('/home/user')
for name in ('work', 'output', 'Desktop'):
    (home / name).mkdir(exist_ok=True)
tree = ElementTree.parse(home / 'input/start.itksnap')
for entry in tree.iter('entry'):
    if entry.get('key') == 'SaveLocation':
        entry.set('value', str(home / 'input'))
    if entry.get('key') == 'AbsolutePath':
        entry.set('value', str(home / 'input' / entry.get('value').split('/')[-1]))
tree.write(home / 'work/start.itksnap', encoding='UTF-8', xml_declaration=True)
launcher = home / 'Desktop/Prostate-Audit.desktop'
launcher.write_text('[Desktop Entry]\nType=Application\nName=Prostate Audit\n'
                    'Exec=itksnap -w /home/user/work/start.itksnap\nTerminal=false\n')
launcher.chmod(0o755)
