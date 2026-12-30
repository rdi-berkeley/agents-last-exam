# MANDREL

## Objective

A composite duct is made by laying prepreg over a reusable aluminium mandrel and curing it in an autoclave. The duct has constant depth, a closed end and one opening. Design the mandrel as separate rigid pieces that can be removed through that opening after curing. Each piece spans the full depth; motion is confined to the supplied two-dimensional plane, and consumable inserts are not permitted.

Write a reusable program that determines the piece boundaries, removal order and extraction paths for a supplied cavity.

## Inputs and workspace

Work in `/home/user`. Each instance consists of two JSON files. Coordinates and translations are in millimetres; areas are in square millimetres.

- `cavity.json`: `polygon` is the cavity boundary as an ordered, clockwise list of `[x, y]` vertices forming a valid simple polygon without holes; the first vertex is not repeated at the end. `port` contains the two endpoints of its open edge, which coincide with two consecutive polygon vertices to within 1e-6 mm, with all other edges treated as walls; `sweep_path` is the design centreline from the closed end to the opening, sampled at approximately 2 mm intervals; `units` is `"mm"`.
- `params.json`: `delta` is the geometric allowance used by the motion checks below, fixed at 1.0 mm; `A_min` is the minimum piece area, fixed at 10000 mm²; `N_max` is the instance-specific maximum number of pieces.

The exterior is the half-plane on the outward side of the line through `port`, as defined by `check.py`. Development examples E1–E3 and a geometric validation utility, `check.py`, are provided in `/home/user/input_materials/examples/`.

The program must handle new cavities beyond the examples. Inputs use the format, `delta`, and `A_min` described here, have coordinates within ±5000 mm, and supply their own `N_max`. Each supplied cavity admits a feasible solution.

## Deliverable and execution

Save your program as `/home/user/base/output/mandrel/solve.py`. You may include supporting files in that same directory. It must contain only regular files and directories, not symbolic links. No report, precomputed example plans, or other deliverable is required.

For each new instance, the program directory is copied into a fresh location. From that directory it is invoked as:

```text
python3 solve.py --cavity <absolute-path-to-cavity.json> --params <absolute-path-to-params.json> --out <absolute-output-directory>
```

The input files are supplied in a fresh temporary directory. The output directory already exists. Write `plan.json` there as a regular file, not a symbolic link, and exit with code 0. Only the files submitted in `/home/user/base/output/mandrel/` are available to the program as workspace files; other workspace files, including the public examples, are not available during evaluation. Read the input paths passed on the command line, not fixed workspace paths.

Each invocation runs on Linux as the unprivileged user `nobody`, with two CPU cores, 8 GiB of memory/address space, a 300-second wall-clock limit, and no network access. The environment is cleared except for:

```text
PATH=/opt/mandrel/bin:/usr/local/bin:/usr/bin:/bin
HOME=/tmp
PYTHONDONTWRITEBYTECODE=1
OMP_NUM_THREADS=2
```

Use Python 3.11 and the preinstalled packages only: numpy 2.4.6, scipy 1.17.1, shapely 2.1.2, trimesh 5.1.0, manifold3d 3.5.3, networkx 3.6.1, and mapbox-earcut 2.1.0. The supplied `/home/user/input_materials/runtime_env/requirements.lock` specifies the dependencies; the same file is also available at `/home/user/runtime_env/requirements.lock`.

For development, use `python3.11` or `/opt/mandrel/bin/python3`. The base system's `python3` is reserved for platform tooling and is a different Python version; evaluation's PATH selects the Python 3.11 interpreter. The development sandbox also has two CPUs and 8192 MiB of memory, with network access disabled, and you have up to 14400 seconds to complete the program.

For example, from `/home/user`, after writing the program you can test E1 using:

```bash
mkdir -p /home/user/base/output/mandrel/example-test
python3.11 /home/user/base/output/mandrel/solve.py \
  --cavity /home/user/input_materials/examples/E1/cavity.json \
  --params /home/user/input_materials/examples/E1/params.json \
  --out /home/user/base/output/mandrel/example-test
python3.11 /home/user/input_materials/examples/check.py \
  /home/user/input_materials/examples/E1 \
  /home/user/base/output/mandrel/example-test/plan.json
```

## Output format

`plan.json` must contain a nonempty `pieces` array. Its order is the removal order. Each entry describes one piece:

- `id`: a unique string identifier. If omitted, the checker uses the array index; identifiers must remain unique after conversion to strings.
- `outer`: at least three `[x, y]` vertices defining a valid simple polygon without holes, in its initial position in cavity coordinates.
- `path`: at least two poses `[tx, ty, theta_deg]`. All coordinates and pose values must be finite. The first pose must be `[0, 0, 0]`, within an absolute tolerance of `1e-9` in each component.

A pose maps each original vertex `p` to `R(theta_deg) p + [tx, ty]`. Angles are in degrees, positive counterclockwise, and rotation is about the coordinate origin. Between consecutive poses, all three pose components are linearly interpolated. Pieces awaiting removal remain at their initial positions; removed pieces no longer obstruct subsequent pieces.

## Acceptance rules

Each generated plan must satisfy the following geometric requirements. The supplied development utility can help you test plans.

1. **Piece count and area.** The number of pieces must not exceed `N_max`. Every piece must have area at least `A_min`, with no area tolerance on this minimum.
2. **Initial placement.** Each piece may have at most 0.25 mm² outside the cavity buffered outward by 0.25 mm. For overlap and coverage, the checker snaps the piece and cavity geometries to a `1e-6` mm grid. The sum of the snapped piece areas minus their union area must be at most 12.5 mm². The area of the snapped cavity left uncovered by that union must be at most 0.5% of the original cavity area.
3. **Motion.** At every checked pose, at most 0.25 mm² of the moving piece may lie outside the union of the cavity buffered outward by `delta` and the exterior half-plane. Its intersection with the union of all remaining pieces buffered inward by `delta` must also have area at most 0.25 mm². Buffering and geometric operations use the supplied checker's Shapely definitions.
4. **Path sampling.** For each pair of consecutive poses, the checker computes the largest Euclidean displacement of any piece vertex between the two endpoint poses, `d`. It sets `n = max(1, ceil(d / 0.5 mm))` and checks the linearly interpolated poses at fractions `1/n, 2/n, ..., 1` of that segment.
5. **Completed extraction.** At the final pose, the entire piece must be contained in the exterior half-plane offset outward by 1 mm from the opening line, using the containment test in `check.py`.

Any piece decomposition and extraction paths satisfying these requirements are acceptable; there is no prescribed reference design to reproduce.
