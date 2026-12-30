const source = await eda.sys_FileSystem.readFileFromFileSystem(__CLI__.args.source);
if (!source) throw new Error("The public native project could not be read");
const project = await eda.sys_FileManager.importProjectByProjectFile(
    source, "EasyEDA Pro", {},
    {operation: "Offline Client Local Path", folderPath: __CLI__.args.folder}
);
if (!project?.uuid) throw new Error("The native project was not imported");
if (!await eda.dmt_Project.openProject(project.uuid)) {
    throw new Error("The imported project could not be opened");
}
if (!await eda.dmt_Project.waitForReady(project.uuid, 60000)) {
    throw new Error("The imported project tree did not become ready");
}
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const boards = await eda.dmt_Pcb.getAllPcbsInfo();
if (!pages.length || !boards.length) {
    throw new Error("The native project must contain both schematic and PCB documents");
}
pages.sort((left, right) => left.name.localeCompare(right.name));
boards.sort((left, right) => left.name.localeCompare(right.name));
const views = [];
for (const [kind, document, primitives] of [
    ["schematic", pages[0], eda.sch_PrimitiveComponent],
    ["pcb", boards[0], eda.pcb_PrimitiveComponent],
]) {
    const tabId = await eda.dmt_EditorControl.openDocument(document.uuid);
    if (!tabId || !await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000)) {
        throw new Error(`The ${kind} document did not open and become ready`);
    }
    const components = await primitives.getAllPrimitiveId();
    if (!components.length) throw new Error(`The ${kind} document has no readable components`);
    views.push({kind, documentUuid: document.uuid, name: document.name, tabId, componentCount: components.length});
}
return {projectUuid: project.uuid, views};
