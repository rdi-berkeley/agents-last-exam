"""AgentHLE task: legal/lbo_covenant_compliance_01."""

from __future__ import annotations

import json
import logging
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

import cua_bench as cb

if __name__ not in sys.modules:
    sys.modules[__name__] = sys.modules.get(__name__, type(sys)(__name__))

from tasks.common_setup import BaseTaskSetup
from tasks.legal.lbo_covenant_compliance_01.scripts.reference_solution import compute_reference
from tasks.legal.lbo_covenant_compliance_01.scripts.score_covenant_audit import score_submission
from tasks.linux_runtime import LinuxTaskConfig

_setup = BaseTaskSetup()

logger = logging.getLogger(__name__)

DOMAIN_NAME = "legal"
TASK_NAME = "lbo_covenant_compliance_01"
VARIANT_NAME = "base"
ASSETS_INPUT_DIR = Path(__file__).resolve().parent / "assets" / "input"


@dataclass
class LboCovenantComplianceConfig(LinuxTaskConfig):
    DOMAIN_NAME: str = DOMAIN_NAME
    TASK_NAME: str = TASK_NAME
    VARIANT_NAME: str = VARIANT_NAME
    REQUIRES_TASK_DATA: bool = False

    @property
    def task_brief_file(self) -> str:
        return f"{self.input_dir}/task_brief.md"

    @property
    def credit_agreement_file(self) -> str:
        return f"{self.input_dir}/credit_agreement_excerpts.md"

    @property
    def output_contract_file(self) -> str:
        return f"{self.input_dir}/output_contract.json"

    @property
    def output_file(self) -> str:
        return f"{self.remote_output_dir}/covenant_audit.json"

    @property
    def task_description(self) -> str:
        return f"""\
You are assisting lender's counsel on an FY2025 covenant compliance audit for Harborview Logistics Holdings, Inc. under its senior secured Credit Agreement.

## Closed-Book Rule

- Use only the staged materials under `{self.input_dir}`.
- Do not use outside web search or external legal or financial knowledge.
- The Credit Agreement excerpts govern all definitions and calculations. Management's non-GAAP Adjusted EBITDA memo is context only and is not covenant-compliant.

## Inputs

- Task brief: `{self.task_brief_file}`
- Credit Agreement excerpts: `{self.credit_agreement_file}`
- Output contract and field schema: `{self.output_contract_file}`
- Supporting schedules in `{self.input_dir}`: consolidated income statement, Portside standalone quarterly results, cost synergy log, debt and cash schedule, and FY2025 cash flow and equity activity.

## Your Task

Using the Credit Agreement definitions and the staged FY2025 schedules (fiscal year ended December 31, 2025; Portside acquired October 1, 2025):

1. Compute permitted restructuring add-backs, Consolidated EBITDA on a Pro Forma Basis, Senior Secured Net Debt, Total Net Debt, and the Senior Secured and Total Net Leverage Ratios.
2. Determine whether the springing financial maintenance covenant is tested as of December 31, 2025, and whether the Borrower is compliant.
3. Compute FY2025 Excess Cash Flow, the applicable ECF Sweep Percentage, and the required mandatory prepayment after the voluntary prepayment credit.
4. Determine whether the proposed $28,000,000 sponsor dividend is permitted under Section 6.08, and the maximum dividend that could be paid immediately under all available baskets and conditions.
5. Determine whether the proposed $22,000,000 senior secured equipment facility may be incurred under Section 6.01, and the maximum new senior secured Indebtedness permitted immediately.

## Deliverable

Write exactly one JSON file here:

- `{self.output_file}`

Report all 15 fields specified in `{self.output_contract_file}` with the exact field names, units, and JSON types required there. Carry full precision through intermediate steps and round final values as specified in `{self.output_contract_file}`. Do not modify files under `{self.input_dir}`.
"""

    def to_metadata(self) -> dict:
        metadata = super().to_metadata()
        metadata.update(
            {
                "task_brief_file": self.task_brief_file,
                "credit_agreement_file": self.credit_agreement_file,
                "output_contract_file": self.output_contract_file,
                "output_file": self.output_file,
            }
        )
        return metadata


config = LboCovenantComplianceConfig()


@cb.tasks_config(split="train")
def load():
    cfg = LboCovenantComplianceConfig()
    return [
        cb.Task(
            description=cfg.task_description,
            metadata=cfg.to_metadata(),
            computer={"provider": "computer", "setup_config": {"os_type": "linux"}},
        )
    ]


@cb.setup_task(split="train")
async def start(task_cfg, session: cb.DesktopSession):
    await _setup(task_cfg, session)
    meta = task_cfg.metadata
    await session.run_command(
        shlex.join(
            [
                "mkdir",
                "-p",
                meta["input_dir"],
                meta["remote_output_dir"],
            ]
        )
        + " && "
        + shlex.join(["rm", "-rf", meta["output_file"], meta["reference_dir"]]),
        check=False,
    )
    for asset in sorted(ASSETS_INPUT_DIR.iterdir()):
        if asset.is_file():
            await session.write_file(
                f"{meta['input_dir']}/{asset.name}", asset.read_text(encoding="utf-8")
            )

    if await session.directory_exists(meta["reference_dir"]) or await session.file_exists(
        meta["reference_dir"]
    ):
        raise RuntimeError(f"[{meta['variant_name']}] reference directory must stay hidden")


@cb.evaluate_task(split="train")
async def evaluate(task_cfg, session: cb.DesktopSession) -> list[float]:
    meta = task_cfg.metadata
    tag = meta["variant_name"]
    output_path = meta["output_file"]

    if await session.directory_exists(output_path) or not await session.file_exists(output_path):
        logger.error("[%s] missing output file: %s", tag, output_path)
        return [0.0]

    try:
        payload = json.loads((await session.read_bytes(output_path)).decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("[%s] malformed output JSON: %s", tag, exc)
        return [0.0]

    answer_key, _ = compute_reference()
    result = score_submission(payload, answer_key)
    logger.info("[%s] evaluation=%s", tag, json.dumps(result, sort_keys=True))
    return [float(result["score"])]


if __name__ == "__main__":
    for task in load():
        print(task.description)
