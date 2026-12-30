# Digitize the AFW (Vogtle) P&ID

Create a structured digital twin of the auxiliary feedwater piping and
instrumentation drawing `/home/user/input/pseudo_AFW (Vogtle).png` for a PRA
engineer. Capture every symbol with its class and applicable actuator, every
flow-carrying pipe, every text line with its transcription and reading direction,
and the pipe connectivity between symbols.

Use the definitions in `/home/user/input/classes.csv` and
`/home/user/input/actuators.csv`, and the annotation conventions in
`/home/user/input/labeling_rules.md`. There is no separate legend sheet.
Draw tight symbol boxes: a valve, its operator and tag circle form one symbol;
a pump and its driver form one symbol. Lock marks are text. Dashed area frames
are not symbols. Trace pipes along their centerlines, stopping at symbol boxes;
include flow-carrying dashed/dotted pipes but not signals or boundaries. Do not
invent pipes. Pipe segment style is optional. Use one box per text line and its
reading direction. Connect symbols through branches but not through another
symbol; crossing pipes connect only where a filled dot is shown.

The supplied manual-mode PnIDAgent Annotator is in `/home/user/software/annotator`.
From `/home/user`, run `bash software/launch.sh` to open the drawing in Google
Chrome at `http://localhost:5001/workspace/pseudo_afw_vogtle`. The Symbols,
Classification, Text, Lines and Graph tabs start empty. In Classification,
“Label Selected…” assigns `CLASS/ACTUATOR`. “Save to Output” writes the files
below. You may also prepare or edit compatible JSON directly; the final files,
not your editing method, are the deliverable.

## Deliverables

Save these five UTF-8 JSON files in `/home/user/output`:

- `pseudo_AFW (Vogtle)_symbols.json`: symbol bounding boxes and IDs.
- `pseudo_AFW (Vogtle)_classification.json`: classes and actuators by symbol ID.
- `pseudo_AFW (Vogtle)_lines.json`: straight pipe segments and coordinate scale.
- `pseudo_AFW (Vogtle)_text.json`: text bounding boxes, transcriptions and directions.
- `pseudo_AFW (Vogtle)_connections.json`: graph nodes and undirected connections.

The complete file schemas, coordinate conventions, allowed defaults, identifier
relations and equivalent serializations are in
`/home/user/input/output_schema.md`. Preserve all five files even if a layer is
empty. A ZIP is not a replacement for the five loose JSON files. No report or
other deliverable is required; additional files and optional editor metadata are
not part of the requested result. Outputs may not contain symbolic links;
every needed file must be copied into the output directory.

The workstation has 4 CPUs, 8 GiB RAM, no GPU, and no external network access.
Python dependencies and the annotation tool are installed locally. You have
129,600 seconds (36 hours).
