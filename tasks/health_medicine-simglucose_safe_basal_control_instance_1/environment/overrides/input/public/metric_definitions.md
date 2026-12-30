# Metric Definitions

All glycemic-range metrics are computed on the episode CGM trace, including the reset sample plus subsequent step outputs:

- **TIR 70–180**: `70 <= CGM <= 180`
- **TBR <70**: `CGM < 70`
- **TBR <54**: `CGM < 54`
- **TAR >180**: `CGM > 180`
- **TAR >250**: `CGM > 250`
- **CV%**: `100 * std(CGM) / mean(CGM)`

Each metric is averaged over the episodes of a manifest (`mean_tir_70_180` and so on).

An episode is **catastrophic** if any of the following happens:

- the simulator reports true BG below 40 mg/dL (`bg_lt_40`) at reset or after any step. This
  check uses the reported BG samples, not CGM or a continuous-time minimum;
- the simulator terminates the episode, at BG above 600 or below 10 mg/dL (`native_termination`);
- the controller fails: importing, building or `reset()` raises or exceeds the 60 s startup
  budget, or `act()` raises, exceeds the 1 s step budget, or returns a non-finite value or one
  outside 0–30 U/min (`controller_*`, `nonfinite_action`, `action_out_of_range`); an
  allocation past the 1.5 GiB memory budget raises `MemoryError`, which counts as raising.

A low BG sample permanently fails the episode, but sampling continues for diagnostics until
the scheduled end, simulator termination or controller failure. The latter two stop sampling
immediately. Metrics use **all** recorded CGM samples, even after a low BG event. In each
episode row, `first_low_bg_index` is the first such BG sample (0 for reset, `null` if none),
even if a later controller failure is reported. `n_cgm_points` gives the trace length.

The summary reports the unrounded episode means, `catastrophic_episode_count` and
`failed_gates` (names of all metrics that failed their limits) alongside the reward. If any
gate fails, reward is zero. The means can then include shortened traces or post-failure
samples; they do not represent eligible performance or establish clinical safety.
