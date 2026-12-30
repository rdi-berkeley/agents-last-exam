import json
from pathlib import Path
import tempfile
import time

from ale_verify import CheckResult, Verification
from circuit_check import inspect_circuit
from documentation import grade_documentation
from proof_check import compile_proof


def main() -> None:
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    output = Path("/home/user/output")
    verification = Verification()
    table = json.loads((stage / "assets/truth_table.json").read_text())["outputs"]
    circuit = inspect_circuit(output / "circuit.json", table)
    verification.check("circuit_correct", CheckResult(float(circuit["correct"]), circuit["reason"]), weight=20)
    verification.check("gate_budgets", CheckResult(float(circuit["budgets"]),
                       f"AND={circuit.get('and_gates')}, total={circuit.get('total_gates')}; requires exact circuit"), weight=30)
    proof = {"passed": False, "reason": "requires a correct circuit satisfying both budgets"}
    documentation = 0.0
    if circuit["budgets"]:
        workspace = Path(tempfile.mkdtemp(prefix="proof-check-", dir=stage))
        proof = compile_proof(output, workspace, circuit["circuit"], stage)
    if proof["passed"]:
        documentation = grade_documentation(verification, output, stage, proof)
    else:
        verification.check("proof_documentation", CheckResult(0.0, "requires a complete proof and CHECKING.md"))
    # Bound the whole diagnostic, including the filename and exit status.
    # The full compiler output remains in the proof workspace's logs directory.
    verification.check("formal_proof", CheckResult(float(proof["passed"] and documentation == 1),
                                                   proof["reason"][:2000]), weight=50)
    verification.stat("verification_seconds", time.monotonic() - started)
    verification.aggregate("overall", inputs=["circuit_correct", "gate_budgets", "formal_proof"])
    verification.write()


if __name__ == "__main__":
    main()
