You are working on a Linux machine without network access to solve a synthetic causal-structure benchmark.

## Input Files
- Task brief: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/task_brief.md`
- Benchmark prompt: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/AGENT_PROMPT_FOR_SYNTHETIC_CAUSAL_TASK.md`
- Sanitized dataset manifest: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/manifest.json`
- Dataset directories: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/public/dataset_###/`
- Runtime manifest: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/runtime_env`
- Python wrapper: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/software/python_causal_env.sh`

## Python
`python3` (Python 3.12) has the packages locked in the runtime manifest installed (NumPy, SciPy, pandas, scikit-learn, statsmodels, networkx), plus Matplotlib, causal-learn and lingam. The wrapper runs it:

```bash
"/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/software/python_causal_env.sh" your_script.py
```

## Your Task
1. Read `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/task_brief.md` and `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/AGENT_PROMPT_FOR_SYNTHETIC_CAUSAL_TASK.md`.
2. Read `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/manifest.json` to get the full sanitized dataset list.
3. For each dataset directory under `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/public`, infer:
   - `scenario`
   - `identification_strategy`
   - `identifiable_effect`
   - `variable_roles`
   - `directed_edges`
   - `latent_confounders`
4. Save one final JSON file at `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/output/submission.json`.

## Output Requirements
- Use the benchmark prompt's conventions for the population mean total effect of switching `T` from 0 to 1. `direct` means no adjustment. Predict the structural motif, not a hidden generator branch; see the prompt for how uncertain IV assumptions affect scoring.
- Predict an observed DAG, choosing one direction per edge. Use `[]` for no latent confounding, not a missing or malformed field.
- The file must be valid JSON.
- Top-level keys must be `benchmark_name` and `predictions`.
- `benchmark_name` must match the staged benchmark value shown in `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/manifest.json`.
- Include exactly one prediction object for every dataset listed in `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input/manifest.json`.
- Use the sanitized dataset ids from the manifest exactly as written.
- Do not modify files under `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/input`.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
