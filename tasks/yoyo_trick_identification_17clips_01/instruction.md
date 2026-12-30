# Identify the yo-yo tricks

Inspect `/home/user/input/clips.mp4` and identify the featured yo-yo trick in each
of its 17 numbered clips. Use the visible `CLIP 01` through `CLIP 17` identifiers.
You may use slow motion and frame stepping.

Give the conventional English trick name, including any distinguishing variant
or stall designation. If a clip features a named transition between two stalls,
give both in performance order, joined with `to` or `+`.

Identify the featured trick or sequence once per clip. Do not list setup mounts,
resets, return-to-hand movements, or repeated cycles separately. For looping clips,
name the looping style. Some excerpts end in a completed hold or contain a partial
loop at an edge; use the complete demonstrated movement. Do not score execution
quality.

Write exactly one workbook to `/home/user/output/trick_log.xlsx`, and leave no
other files in `/home/user/output`. It must contain one visible worksheet named
`tricks`, with these two headers in row 1, in this order:

`clip_id`, `trick_name`

Include exactly 17 data rows in ascending clip order. Use numeric cells for IDs
1 through 17 and text cells for trick names. Use plain values, without formulas.

Do not include totals, explanations, extra columns or worksheets, blank internal
rows, hidden rows or columns, merged cells, comments, defined names, hyperlinks,
embedded objects, macros, or external links. Capitalization, punctuation and
documented name variants are accepted; the distinguishing trick names and clip
assignments must be correct. Cosmetic spreadsheet formatting is not required.

Work offline from the supplied video. General yo-yo terminology may be used, but
do not search for the source, identify the performer or event, retrieve external
trick lists, or reconstruct answers from a remembered compilation. Do not use
Internet access, connected applications, saved memory, or previous conversations.
Base every clip assignment on the visible performance.

The Linux environment has 2 CPUs, 4096 MiB memory, Python 3.12.14, FFmpeg/ffprobe
6.1.1, Pillow, openpyxl and XlsxWriter available offline. You have 30 minutes.
Keep intermediate frames and other scratch files outside `/home/user/output`.
