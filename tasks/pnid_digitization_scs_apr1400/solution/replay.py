import json
import shutil
from pathlib import Path
from urllib.request import Request, urlopen


def main():
    reference = Path('assets/annotator_output')
    session = Path('/home/user/software/sessions/pseudo_scs_apr1400')
    output = Path('/home/user/output')
    files = sorted(reference.glob('*.json'))
    assert len(files) == 5
    for source in files:
        shutil.copyfile(source, session / source.name)
    request = Request(
        'http://127.0.0.1:5001/api/session/pseudo_scs_apr1400/export/save',
        data=b'{}', headers={'Content-Type': 'application/json'}, method='POST',
    )
    with urlopen(request, timeout=30) as response:
        result = json.load(response)
    assert result['success'], result
    assert set(result['files']) == {source.name for source in files}
    for source in files:
        assert (output / source.name).is_file()
        json.loads((output / source.name).read_text())
    print('Supplied expert annotation replayed through the shipped Annotator Save to Output endpoint.')


if __name__ == '__main__':
    main()
