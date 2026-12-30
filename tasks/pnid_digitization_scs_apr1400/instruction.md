# Digitize SCS (APR1400)

Create a structured digital twin of the supplied shutdown-cooling-system piping
and instrumentation diagram for a probabilistic risk assessment engineer. Annotate
every symbol with its class and applicable actuator, every flow pipe, every text
line with its transcription and reading direction, and all direct pipe connectivity
between symbols.

## Workspace

The drawing is `/home/user/input/pseudo_SCS_APR1400.png`. Follow
`/home/user/input/labeling_rules.md`; the complete class and actuator vocabularies
and definitions are in `/home/user/input/classes.csv` and
`/home/user/input/actuators.csv`. No legend sheet is supplied.

PnIDAgent Annotator is installed in `/home/user/software/annotator/`, in manual
mode with all dependencies available offline. Open it in Chrome with:

```bash
cd /home/user
bash software/launch.sh
```

The local workspace is `http://localhost:5001/workspace/pseudo_scs_apr1400`.
It starts with empty annotations and provides Symbols, Classification, Text,
Lines, and Graph tabs. Your environment has 2 CPUs, 8192 MiB RAM, no GPU, no
internet access, and a 129600-second (36-hour) task budget.

## Annotation requirements

- Draw one tight box per symbol. A valve, its operator, and its attached tag circle
  form one symbol; nearby lock marks are text. A pump and its driver form one
  symbol. Text, dashed enclosure frames, flow arrows, and pipe code-break marks
  are not symbols.
- Assign every symbol its class and, for valves, dampers, and pumps, its actuator
  using the supplied codes. The Classification tab's “Label Selected…” dialog
  stores `CLASS/ACTUATOR` labels.
- Trace flow pipes as straight centerline segments stopping at symbol boxes.
  Include flow pipes drawn dashed or dotted, but not signal lines or area and
  containment boundaries. Do not invent pipes. Solid/dashed styling is optional;
  the geometry must represent the pipe network.
- Box each text line and transcribe what is printed, including tags and notes.
  Set its reading direction: `0` upright; `cw` when the crop must turn clockwise
  to become upright (text runs bottom to top); `ccw` for the opposite; `180` for
  upside-down text.
- Connect each unordered pair of symbols joined by a pipe, allowing branch
  points but not passage through an intervening symbol. Crossing pipes connect
  only at a filled junction dot.

## Deliverables

Save these five JSON files in `/home/user/output/`:

1. `pseudo_SCS_APR1400_symbols.json` — symbol bounding boxes and IDs.
2. `pseudo_SCS_APR1400_classification.json` — symbol classes and actuators.
3. `pseudo_SCS_APR1400_lines.json` — pipe segments and editor coordinate scale.
4. `pseudo_SCS_APR1400_text.json` — text boxes, transcriptions, reading directions.
5. `pseudo_SCS_APR1400_connections.json` — graph nodes and symbol-to-symbol links.

The complete native JSON interface, coordinate conventions, defaults, and permitted
equivalent representations are documented in `/home/user/input/output_schema.md`.
“Save to Output” writes these files. A ZIP alone does not substitute for them;
unpack any exported ZIP into the output directory. Only these five files are the
deliverable; no report, screenshots, or work log is required. You may edit through
the tool or otherwise produce compatible native files.

Outputs may not contain symbolic links. Copy every needed file into the output
directory as a regular file rather than linking to another location.
