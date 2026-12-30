from pathlib import Path
import json
import shutil
import subprocess


def main():
    destination = Path('/home/user/output')
    destination.mkdir(exist_ok=True)
    source = Path('assets/reference')
    excluded = {'Rubric.txt', 'Self_Assessment.txt', 'Power_Stage_Comparison.txt'}
    for path in source.iterdir():
        if path.name in excluded:
            continue
        if path.is_dir():
            shutil.copytree(path, destination / path.name, dirs_exist_ok=True)
        else:
            shutil.copy2(path, destination / path.name)
    shutil.copy2(source / 'B2_Reference.epro2', destination / 'B2_Revised.epro2')
    shutil.copy2('/home/user/input/Power_Module.epro2', destination / 'Power_Module.epro2')
    completed = subprocess.run(['easyeda-pro', '--help'], text=True, capture_output=True, timeout=60)
    print(completed.stdout[:8000], completed.stderr[:2000], flush=True)
    completed.check_returncode()
    opened = subprocess.run(['easyeda-pro', 'open', '--headless'], text=True, capture_output=True, timeout=120)
    print('Editor opening smoke check:', opened.stdout[:8000], opened.stderr[:2000], flush=True)
    opened.check_returncode()
    envelope = json.loads(opened.stdout)
    assert envelope['ok'], 'Editor did not open successfully'
    session = str(envelope['value']['sessionId'])
    try:
        Path('/home/user/work/oracle-native').mkdir(exist_ok=True)
        shutil.chown('/home/user/work/oracle-native', user='user', group='user')
        code = "const file = await eda.sys_FileSystem.readFileFromFileSystem('/home/user/output/B2_Revised.epro2'); if (!file) throw new Error('Native file read failed');\n"
        code += "const project = await eda.sys_FileManager.importProjectByProjectFile(file, 'EasyEDA Pro', {}, {operation:'Offline Client Local Path', folderPath:'/home/user/work/oracle-native', fileFormat:'eprj3'});\n"
        code += "if (!project?.uuid) throw new Error('Native import returned no project'); await eda.dmt_Project.openProject(project.uuid); await eda.dmt_Project.waitForReady(project.uuid,30000); const boards=await eda.dmt_Pcb.getAllPcbsInfo(); const pages=await eda.dmt_Schematic.getAllSchematicPagesInfo(); if (!boards.length || !pages.length) throw new Error('Imported project lacks design views'); return {pcb_count:boards.length,schematic_page_count:pages.length};"
        code_path = Path('/home/user/work/oracle-native-smoke.js')
        code_path.write_text(code)
        checked = subprocess.run(['easyeda-pro', 'invoke', '--session', session, '--ext-uuid', 'eda', '--code-file', str(code_path), '--timeout', '120000'], text=True, capture_output=True, timeout=150)
        print('Native reopening check:', checked.stdout[:8000], checked.stderr[:2000], flush=True)
        checked.check_returncode()
        assert json.loads(checked.stdout)['ok'], 'Native reopening failed'
    finally:
        subprocess.run(['easyeda-pro', 'session', 'close', '--session', session, '--destroy'], timeout=30, check=True)


if __name__ == '__main__':
    main()
