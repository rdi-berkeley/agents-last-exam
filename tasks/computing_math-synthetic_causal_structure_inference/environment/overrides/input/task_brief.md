# Synthetic Causal Structure Inference

You are solving a local synthetic causal-structure benchmark on Linux, without network access.

## Read First
- Benchmark prompt: `AGENT_PROMPT_FOR_SYNTHETIC_CAUSAL_TASK.md`
- Dataset manifest: `manifest.json`
- Dataset directories: `public/<dataset_id>/`

## Python
The system `python3` (3.12) has the packages locked in `runtime_env/uv.lock` installed, plus
Matplotlib, causal-learn and lingam. The wrapper below runs it:

```bash
"/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/software/python_causal_env.sh" your_script.py
```

## What You Must Produce
- Final file: `/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base/output/submission.json`

The final JSON must contain one prediction object for every dataset listed in `manifest.json`.
Use the benchmark prompt's conventions for the population mean total treatment effect, strategy and roles.
Predict an observed DAG with one direction per edge and use `[]` for no latent confounding.
Do not modify files under `input/`.
