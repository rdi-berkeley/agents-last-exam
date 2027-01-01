<div align="center">

<h1>
  <img src="assets/logo.png" alt="" width="43" valign="middle" />
  &nbsp;&nbsp;Agents' Last Exam
</h1>

*Challenge and measure AI agents on economically valuable, real-world tasks.*

[![Website](https://img.shields.io/badge/agents--last--exam.org-4285F4?style=for-the-badge&logo=googlechrome&logoColor=white)](https://agents-last-exam.org/)
[![arXiv](https://img.shields.io/badge/arXiv-2606.05405-B31B1B?style=for-the-badge&logo=arxiv&logoColor=white)](https://arxiv.org/abs/2606.05405)
[![Hugging Face](https://img.shields.io/badge/Hugging%20Face-ALE-FF9D00?style=for-the-badge&logo=huggingface&logoColor=white)](https://huggingface.co/agents-last-exam)
[![License: Apache-2.0](https://img.shields.io/badge/software-Apache--2.0-D22128?style=for-the-badge&logo=apache&logoColor=white)](LICENSE)
[![License: CC BY 4.0](https://img.shields.io/badge/data-CC--BY--4.0-EF9421?style=for-the-badge&logo=creativecommons&logoColor=white)](LICENSE-DATA)
[![Mailing list](https://img.shields.io/badge/news-subscribe-7C3AED?style=for-the-badge&logo=gmail&logoColor=white)](https://groups.google.com/g/agenthle-news)

Led by **[UC Berkeley RDI](https://rdi.berkeley.edu/)** × **RDI Foundation**

[Task list](docs/tasks.md) · [Run a task](#run-a-task) · [Task assets](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-1.5-assets) · [ALE v1.1](archive/v1.1)

<br/>

<a href="assets/teaser.pdf"><img src="assets/teaser.png" alt="ALE benchmark: domains and example workflows" width="100%" /></a>

</div>

---

Agents' Last Exam (ALE) measures AI agents on long-horizon professional work with verifiable outcomes. Each task gives an agent a real working environment and a job to finish. A hidden grader then scores what the agent delivers.

**ALE v1.5 is the current version.** It has **112 tasks across 13 fields**, from circuit design and medical imaging to P&ID digitization and database reconstruction. The [task list](docs/tasks.md) links to every one.

## What's new in v1.5

- **New tasks.** 94 of the 112 tasks are new to ALE. The other 18 are v1.1 tasks rebuilt with revised environments and graders.
- **New framework.** Tasks now run on [Orbit](https://github.com/AgentsLastExam/orbit) instead of the `ale_run` toolkit used for v1.1.
- **Self-contained tasks.** Each task folder holds its own instructions, image definition, resource limits and grader. 102 of the 112 tasks run without network access.

### Orbit and Harbor

**Orbit is an open-source package that is backward compatible with Harbor.** It keeps Harbor's task layout (`task.toml`, `instruction.md`, `environment/`, `tests/`, `solution/`) and the names and meanings of the fields it shares, so existing Harbor tasks load with few or no edits. A few Harbor fields are not supported. Orbit names them when it loads a task, and the [compatibility notes](https://github.com/AgentsLastExam/orbit/blob/main/docs/specs/task-authoring.md#harbor-compatibility) list the details.

Orbit mainly adds what ALE needed beyond Harbor:

| Need | What Orbit adds |
|:---|:---|
| Trustworthy grading | Graders can run in a separate, clean sandbox. Calibration cases check that a grader gives known submissions the expected score. |
| Realistic environments | Linux containers and full virtual machines, with network rules set separately for the agent and the grader. |
| Large task materials | Inputs and references live in a Hugging Face dataset, outside Git. |
| Reproducible experiments | Each run records the exact task, image, agent version and settings. Interrupted batches can resume. |

Read [Why Orbit](https://github.com/AgentsLastExam/orbit/blob/main/docs/why-orbit.md) for the reasoning behind these choices.

## Run a task

Start with [ligand coordinating atom prediction](tasks/ligand_catoms_instance1/instruction.md), a small Linux task that needs 2 CPUs, 4 GiB of memory and no LLM judge.

**1. Set up Orbit.** On a [supported host](https://github.com/AgentsLastExam/orbit/blob/main/docs/guides/setup.md), install Git, [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/). Keep the two checkouts side by side.

```bash
git clone https://github.com/rdi-berkeley/agents-last-exam.git
git clone https://github.com/AgentsLastExam/orbit.git
cd orbit
just bootstrap
just doctor
```

**2. Download the task's assets.** They are in the open dataset [agents-last-exam-1.5-assets](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-1.5-assets). No access request or login is needed.

```bash
cd ../agents-last-exam
uv run scripts/pull_assets.py ligand_catoms_instance1
```

Use this script rather than `orbit assets pull`, which looks for a dataset with the same name as the repository.

**3. Run it.** The oracle runs the reference solution and needs no model key. For an agent, put your provider key in Orbit's local `.env`.

```bash
cd ../orbit
task=../agents-last-exam/tasks/ligand_catoms_instance1
uv run orbit run "$task" --agent oracle
uv run orbit run "$task" --agent codex-cli --model "${MODEL:?Set MODEL first}" \
  --auth api-key --set agent.settings.reasoning_effort=high
```

Check `task.toml` for a task's hardware, network and time limits. Tasks marked "LLM judge" in the [task list](docs/tasks.md) also need [judge settings](docs/llm-judge.md).

## Where everything lives

| Version | Code | Data |
|:---|:---|:---|
| **v1.5** (current) | [`tasks/`](tasks) in this repository | [agents-last-exam](https://huggingface.co/datasets/agents-last-exam/agents-last-exam): task index<br/>[agents-last-exam-1.5-assets](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-1.5-assets): task assets |
| **v1.1** (archived) | [`archive/v1.1/`](archive/v1.1), or tag [`v1.1`](https://github.com/rdi-berkeley/agents-last-exam/tree/v1.1) with the original layout | [agents-last-exam-data](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-data): task inputs<br/>[agents-last-exam-reference](https://huggingface.co/datasets/agents-last-exam/agents-last-exam-reference): grader references |

v1.1 and v1.5 use different tasks and graders, so scores from the two versions are not comparable.

## Questions

Open an [issue](https://github.com/rdi-berkeley/agents-last-exam/issues) or join our [Discord](https://discord.gg/jsG4Th3aVt).

## Citation and licensing

Please cite [Agents' Last Exam](https://arxiv.org/abs/2606.05405) and name the version and commit you used.

Software in this repository is available under the [Apache License 2.0](LICENSE), and benchmark data under [CC BY 4.0](LICENSE-DATA). Third-party software and data keep their own terms.
