from pathlib import Path
import subprocess
import sys


def main():
    source, destination = map(Path, sys.argv[1:])
    tools = Path(__file__).resolve().parent
    destination.mkdir(parents=True, exist_ok=True)
    for script in ['import_project.py', 'restore_copper.py', 'settings.py']:
        subprocess.run([sys.executable, str(tools / script), str(source), str(destination)], check=True, timeout=600)
    for board in ['Arm', 'Hand']:
        folder = destination / board
        subprocess.run(['kicad-cli-nightly', 'pcb', 'drc', '--refill-zones', '--save-board',
                        '--format', 'json', '-o', str(folder / 'native-drc.json'),
                        str(folder / (board + '.kicad_pcb'))], check=True, timeout=300)
        for name in [board + '.epro2', board + '.kicad_prl', 'drc.json', 'arc-findings.json']:
            (folder / name).unlink(missing_ok=True)


if __name__ == '__main__':
    main()
