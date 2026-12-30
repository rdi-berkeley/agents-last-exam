# Limited-Angle CT Reconstruction With DPS

You are given a limited-angle fan-beam CT sinogram with 720 detector views over
a 90 degree acquisition arc. The measurements contain Poisson photon noise
(`i0 = 1e6` photons per detector bin before attenuation). Reconstruct the hidden
full-view attenuation image using Diffusion Posterior Sampling (DPS) or a
compatible DPS-style method.

## Required output

Write both files under `/media/user/data/agenthle/health_medicine/limited_angle_ct_dps_reconstruction/base/output/`:

- `reconstruction.npy` — a finite real numeric `(512, 512)` NumPy array in attenuation units (1/mm).
- `replay.json` — a recipe to reproduce that image from the staged sinogram and checkpoint. No submitted code is executed.

## Suggested workflow

1. Inspect `geometry.json`, `model_card.md`, and `sinogram.npy`.
2. Configure the LEAP fan-beam geometry from `geometry.json`, using the
   `limited_angle` scenario: its angle array, detector convention and image
   orientation are given there.
3. Load the DDPM checkpoint from `ddpm_CT.pth` using the architecture and scheduler in `model_card.md`.
4. Reconstruct the image with DPS or a compatible method that combines the measurement likelihood and diffusion prior.
5. Encode your final computation, including any warm start, refinement and ensemble, in `output/replay.json`. From the task directory run `python input/ct_replay.py` to write `output/reconstruction.npy` from it. You can also render directly from Python or save an equivalent array.

## Evaluation

The reconstruction is compared with the hidden reference image on the central
480x480 crop (rows and columns 16 to 495), with `data_range = 0.04`:

- PSNR = 10 log10(0.04^2 / MSE) must be at least 24.5 dB.
- SSIM, as computed by `skimage.metrics.structural_similarity` with its defaults
  (7x7 uniform window, sample covariance, K1 = 0.01, K2 = 0.03) and
  `data_range = 0.04`, must be at least 0.84.

Both must hold **and** the method check must pass. The score is binary; the two
measurements and their signed margins are reported separately. The range is for
the metrics; it is not a clipping requirement. Missing or invalid deliveries score 0.

## Method check

The verifier reruns the recipe in a clean copy of the environment. Its last node
must use the staged UNet predictions (or derivatives) and CT conditioning from
the staged measurements via backprojection or FBP. Each must have an array
path to the output; reducing either input to a scalar alone does not qualify.
The replay must match the delivered image to within 0.00001 whole-image RMSE
after float32 conversion. With the same random streams, three independent
sensitivity checks rerun the recipe:

- Replace the field returned by each `eps` or `vjp` call with zeros.
- Reflect each returned `eps` or `vjp` field vertically. For `vjp`, the
  intervention is on the returned gradient, not the input vector.
- With the original UNet, multiply each view's post-log line integrals by
  gains rising linearly from 0.8 to 1.0 across the detector columns. This
  changes the profile as well as the scale, even for normalized measurements.

If a probe becomes numerically undefined (for example, division by a zero
field norm), it gets one weaker intervention. Respectively, these use
`0.75 * field + 0.125 * field[:, ::-1]`,
`0.875 * field + 0.125 * field[::-1, :]`, or gains rising from 0.98 to 1.0.
The first retry alters both magnitude and pattern so that normalization alone
does not undo it. A finite but insufficient effect never triggers a retry.
Invalid recipes and failed clean replays cannot qualify through retries.

Each of the three checks must resolve a finite change greater than 0.0001 RMS
relative to the clean replay. Absolute pixel differences are capped at 0.004
before computing this RMS so isolated outliers do not establish contribution.
These are influence checks, not additional fidelity minima on the perturbed
images. Use the prior and the measurements in the reconstruction itself, not
as flags or unrelated decorations. There is no fixed sampler or step count.

## Recipe interface

Work from the task directory. `from input.ct_replay import Plan, render` imports
the supplied builder. `plan = Plan()` creates a graph. `plan('sino')` and
`plan('noise', seed)` return symbolic arrays; `plan('eps', state, timestep)`
returns a symbolic prediction. Use ordinary Python loops to build updates from
these values; `+`, `-`, `*`, `/` create nodes, not immediate computations.
For instance `plan('sum', residual * residual)` represents a scalar reduction.
Finish with `plan.save('output/replay.json', image)` and `render(Path.cwd())`
(`from pathlib import Path`). Only the final graph has to be replayable, not
your experimentation. The module also exposes `load_plan(path)`,
`Physics(Path('input'))` and `replay(nodes, physics, prior='normal', data_scale=1.0)`.
The three probe options are `prior='off'`, `prior='reflected'` and `data_scale=0.9`;
their numerical retries use `prior='reduced'`, `prior='mixed'` and `data_scale=0.99`.
`data_scale` is the mean of the detector gains, not a uniform multiplier.

The JSON is a list of `[operation, operand, ...]` nodes in evaluation order.
Numbers are scalar literals; strings are zero-based indices of earlier nodes
(e.g., `["mul", "2", 0.04]`). No file names, array literals or callbacks.
Available operations and argument order:

- `sino()` returns the `(720,1024)` post-log data. `project(image)`, `back(rays)`
  and `fbp(rays)` use LEAP in the stated geometry, with float32 inputs and outputs.
- `image(scalar)` and `rays(scalar)` fill float64 arrays of the corresponding shape.
  `noise(seed)` draws a standard normal float64 image using NumPy `default_rng`;
  repeated uses of the same literal unsigned 32-bit seed advance the same stream.
- `abar(t)` returns the model-card cumulative alpha. `eps(state,t)` returns
  the UNet output at integer timestep 0–999 for a model-space image.
  `vjp(state,t,vector)` returns its input Jacobian transposed times an image
  vector. The model computes in float32 and returns float64 arrays.
- NumPy unary: `abs`, `neg`, `sqrt`, `exp`, `log`, `sum` (all elements,
  float64 accumulator), `f32`, `f64`. Binary: `add`, `sub`, `mul`, `div`,
  `min`, `max`, `lt`, `gt`. `where(condition,yes,no)` selects elementwise.
  All nodes are evaluated, so guard denominators before division.
- `box(array,width,axis)` and `gaussian(array,sigma)` use SciPy ndimage defaults
  (width 1–1024, sigma 0–32); `roll(array,shift,axis)` uses NumPy (shift ±1024
  or less). Axes are 0 or 1.

Each file is limited to 16 MiB. Recipes support up to 250,000 nodes and 1 GiB
of simultaneously retained operands; reuse nodes and accumulate ensembles
incrementally. Allow time for four replays (plus any numerical retries) within the 6-hour verifier budget
on 16 CPUs. The agent's own time budget is unchanged.

## Runtime notes

- `python` (Python 3.12) has PyTorch 2.11.0 (CPU), diffusers 0.37.1, NumPy 1.26.4,
  SciPy, scikit-image, Matplotlib and LEAP (`leapctype`, `leaptorch`, CPU build) installed.
- The machine has 16 CPUs, no GPU and no network access. `OMP_NUM_THREADS` is 16, so
  PyTorch uses 16 threads, and `OMP_WAIT_POLICY` is `PASSIVE`, so idle OpenMP threads do
  not spin. LEAP's CPU projector ignores `OMP_NUM_THREADS` and starts one thread per CPU
  the process may run on; when `nproc` reports more than 16, running LEAP under `taskset`
  with 16 CPUs avoids oversubscribing the limit.
- LEAP's TV functions and image filters (`TVgradient`, `TV_denoise`, `diffuse`, `BlurFilter`,
  `MedianFilter` and the rest) need its GPU build: in this CPU build they print
  `Error: GPU routines not included in this release!` and change nothing, so TV or filter
  regularizers in `RWLS` or `ASDPOCS` have no effect.
- Do not download external checkpoints or reference images.
