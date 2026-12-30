# Reproduce three knitted swatches on a flat knitting machine

You are a knitting technician at a knitwear mill. A customer sent three knitted
swatches and wants them reproduced exactly on the mill's V-bed flat knitting
machine. For each swatch you have its photographs. Read its structure stitch by
stitch (knit and purl stitches, tucks, slipped stitches, the crossings of cables
and twisted stitches, eyelets and their decreases, and the colour of each row)
and write the machine program that knits it.

## The machine

- Two needle beds, front (`f`) and back (`b`), of 200 needles each, numbered
  0 to 199. At racking R (an integer from -4 to 4), front needle n faces back
  needle n - R.
- Yarn carriers 1 to 6. Carrier 1 holds the brown wool, carrier 2 the navy wool,
  and carrier 6 the waste yarn of the bind-off.
- A needle holds at most 4 loops. The supplied machine accepts at most 400,000
  operations per program.

Programs are knitout version 2 in the following subset, one operation per line.
`D` is the direction (`+` or `-`), `N` a needle such as `f12` or `b3`, and `CS`
one or more carriers.

- `in C`, `inhook C`: bring carrier C into work; `out C`, `outhook C`: take it
  out of work. `releasehook C` has no effect here.
- `rack R`: set the racking.
- `knit D N CS`: the carriers form a new loop on N, pulled through every loop
  N holds; those loops leave the needle and stay in the fabric under the new
  one. Knitting an empty needle makes a loop pulled through nothing (a yarn-over:
  the eyelet of lace).
- `tuck D N CS`: the carriers form a new loop on N; the loops it holds stay on it.
- `miss D N CS`: the carriers move past N without forming a loop (the yarn floats
  past).
- `xfer N N2`: every loop of N moves to N2, the needle on the other bed that N
  faces; the moved loops lie on top of the loops N2 holds. Of two groups of loops
  whose moves cross (a cable), the group moved to its new wales last lies on top
  in the fabric. Taking a loop to the other bed and back within its wale (as to
  purl it) is not a move.
- `drop N`: N lets its loops go.
- Lines starting with `;` are comments; the first line is `;!knitout-2`.

A stitch's kind follows from the bed it is formed on: a loop knitted on the
front bed shows as a knit stitch on the swatch's front, one knitted on the back
bed as a purl stitch.

## Input and software

Work in `/home/user`. Read-only inputs are in `/home/user/input`:

- `photos/<swatch>_front.png`, `_back.png` (the swatch turned over about its
  vertical axis), `_raking.png` (the front under a low light from the left),
  `_closeup_low.png` and `_closeup_high.png` (close-ups of the middle of the
  front's lower and upper halves), for `panel1`, `panel2` and `panel3`.
  Each swatch lies on a board, at a slight angle.
- The swatches were knitted on this machine, on front needles f10 to f69
  (60 wales), by programs that start with the mill's cast-on and end with its
  bind-off. The cast-on is each swatch's bottom edge; the swatch came off the
  machine at its top on waste yarn, which was then removed. The pattern rows
  lie in between.
- `runtime_env/` contains the supplied Python project and its frozen `uv.lock`.
  Its Python 3.12 environment, with NumPy, SciPy and OpenCV, is already installed
  at `/opt/knit-env`. Use `/opt/knit-env/bin/python`; no download is needed.

Read-only software is in `/home/user/software`:

- `knit_helpers.py`: the mill's program header, cast-on and bind-off, which every
  program must use. Its docstring explains how to put your pattern between them
  and pass the carriers to the bind-off. Preserve the helper's operations and
  `;PATTERN-START` / `;PATTERN-END` markers; ordinary comments and whitespace may
  differ.
- `knit_machine.py`: the machine; it runs a program and reports an error if the
  machine cannot knit it.
- `check_program.py`: runs a program on the machine and prints the stitch chart
  of its pattern rows. For example:
  `/opt/knit-env/bin/python /home/user/software/check_program.py /home/user/output/panel1.k`.

The Linux environment has 4 CPUs and 8 GiB RAM. Network access is disabled;
the supplied software and numerical/image-processing packages are available
offline. You may use any available tools and write your own tools.

## Deliverable

Produce `/home/user/output/panel1.k`, `/home/user/output/panel2.k` and
`/home/user/output/panel3.k`: for each swatch, a UTF-8 knitout program that the
machine knits without error, starting with `knit_helpers`' header and cast-on
and ending with its bind-off, whose pattern rows knit the swatch's pattern.
Each program must be a regular file of at most 5,000,000 bytes.

The output directory must not contain symbolic links. Copy every needed file
into it rather than linking to files elsewhere. No report or other deliverable
is required.

## Assessment

Each program is run on the machine, and the fabric it knits is compared with the
swatch, stitch by stitch over the pattern rows: each stitch's kind (knit, purl,
tuck, or none where the yarn floated past), its colour, and the loops it is
pulled through (the rows and wales they come from, how a cable's loops cross over
and under, and in which order the loops of a decrease lie). A swatch counts only
when nearly all of its stitches are right. The swatches count equally.
