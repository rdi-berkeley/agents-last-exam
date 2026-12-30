# Digitize the Davis–Besse AFW diagram

Create a structured digital twin of the supplied auxiliary feedwater P&ID page for a PRA engineer: identify every system symbol and its class/actuator, trace every flow pipe, transcribe every text line with its reading direction, and record direct pipe connectivity between symbols.

Work in `/home/user`. The drawing is `input/pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5.png`. Follow `input/labeling_rules.md`, `input/classes.csv` and `input/actuators.csv`. These class definitions use AP1000/APR1400 P&ID conventions; no separate legend sheet is supplied.

The supplied PnIDAgent Annotator runs locally in manual mode. Run `bash software/launch.sh` to open the loaded page in Chrome. Its Symbols, Classification, Text, Lines and Graph tabs edit the five annotation layers. Select symbols and use “Label Selected…” for class/actuator labels; “Save to Output” saves the deliverables. The output directory starts empty. There is no ML pipeline, model weights, GPU or external network access. Python and all required tool dependencies are installed. You have 4 CPUs, 8192 MiB memory and up to 129600 seconds.

## Annotation requirements

- Draw a tight box around each system symbol. A valve, its operator and its attached tag circle form one symbol; adjacent lock marks are text. A pump and its driver form one symbol. Dashed frames and text are not symbols.
- Assign each symbol a class from the supplied class list, and assign actuators to valves, dampers and pumps using the supplied rules. The annotation label is `CLASS` or `CLASS/ACTUATOR`.
- Trace flow pipes along their centerlines as straight segments ending at symbol boxes. Include flow pipes drawn dashed or dotted; exclude signal lines and area/containment boundaries. Do not invent lines where none are drawn. Solid/dashed styling is optional; retain the geometry.
- Box each text line and transcribe it, including labels and title/legend text. Record its reading direction: `0`, `cw`, `ccw` or `180`, as defined in the labeling rules.
- Connect pairs of symbols joined by pipes, including paths through branch points but not through another symbol. Pipe crossings connect only when a filled dot is present.

## Deliverables

Save these five UTF-8 JSON files in `/home/user/output/`:

1. `pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5_symbols.json` — symbol boxes and their IDs.
2. `pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5_classification.json` — labels associated with symbol IDs.
3. `pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5_lines.json` — pipe segments and coordinate-scale information.
4. `pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5_text.json` — text boxes, transcriptions and reading directions.
5. `pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5_connections.json` — symbol nodes and undirected connectivity links.

The complete file schemas and coordinate conventions are in `/home/user/input/output-schema.md`. Native “Save to Output” exports use these schemas; equivalent JSON construction is also acceptable. IDs, record order and segment subdivision are free when the same annotation is represented. A ZIP is not a substitute for these five files. No report, screenshots or extra deliverables are required. Outputs may not contain symbolic links; copy every needed file into the output directory as a regular file containing its own content.
