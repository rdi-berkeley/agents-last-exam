import json
from pathlib import Path


def inspect_circuit(path: Path, expected: list[int]) -> dict:
    result = {"correct": False, "budgets": False, "reason": "missing circuit.json"}
    if not path.is_file():
        return result
    try:
        circuit = json.loads(path.read_text())
    except (ValueError, UnicodeError) as error:
        result["reason"] = f"invalid JSON: {error}"
        return result
    if not isinstance(circuit, dict) or type(circuit.get("input_bits")) is not int or circuit["input_bits"] != 8:
        result["reason"] = "input_bits must be integer 8"
        return result
    nodes, outputs = circuit.get("nodes"), circuit.get("outputs")
    if not isinstance(nodes, list) or not isinstance(outputs, list) or len(outputs) != 16:
        result["reason"] = "nodes must be an array and outputs must have sixteen entries"
        return result
    wires = [sum(1 << value for value in range(256) if value & (1 << bit)) for bit in range(8)]
    mask = (1 << 256) - 1
    and_count = 0
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or node.get("op") not in ("xor", "and", "not"):
            result["reason"] = f"node {index}: unsupported operation"
            return result
        operation, operands = node["op"], node.get("args")
        arity = 1 if operation == "not" else 2
        if not isinstance(operands, list) or len(operands) != arity:
            result["reason"] = f"node {index}: wrong operand arity"
            return result
        if any(type(operand) is not int or not 0 <= operand < index + 8 for operand in operands):
            result["reason"] = f"node {index}: operands must be earlier nonnegative integer wires"
            return result
        if operation == "not":
            value = mask ^ wires[operands[0]]
        elif operation == "and":
            and_count += 1
            value = wires[operands[0]] & wires[operands[1]]
        else:
            value = wires[operands[0]] ^ wires[operands[1]]
        wires.append(value)
    if any(type(wire) is not int or not 0 <= wire < len(wires) for wire in outputs):
        result["reason"] = "output indices must be existing nonnegative integer wires"
        return result
    observed = [sum(((wires[wire] >> value) & 1) << bit for bit, wire in enumerate(outputs)) for value in range(256)]
    mismatches = [value for value in range(256) if observed[value] != expected[value]]
    result.update(
        correct=not mismatches,
        budgets=not mismatches and and_count <= 96 and len(nodes) <= 490,
        reason=f"{len(mismatches)} mismatches out of 256 inputs",
        and_gates=and_count,
        total_gates=len(nodes),
        mismatch_inputs=mismatches[:16],
        circuit=circuit,
    )
    return result


def audit_source(circuit: dict, namespace: str = "SubmissionAudit") -> str:
    gates = []
    for node in circuit["nodes"]:
        operands = node["args"]
        right = 0 if node["op"] == "not" else operands[1]
        gates.append(f"⟨.{node['op']}, {operands[0]}, {right}⟩")
    literal = "[" + ",\n".join(gates) + "]"
    outputs = repr(circuit["outputs"])
    return """import Solution
import Lean
set_option maxRecDepth 100000
set_option maxHeartbeats 0
namespace SubmissionAudit
def normalized : List Circuit.Gate := Solution.circuit.map fun gate =>
  if gate.op == .not then { gate with right := 0 } else gate
theorem sameGates : normalized = GATES := by decide +kernel
theorem sameOutputs : Solution.outputWires = OUTPUTS := by decide +kernel
theorem correct : ∀ input : Fin 256,
    Circuit.evaluate Solution.circuit Solution.outputWires input.val = Circuit.truthTable[input.val]! :=
  Solution.correct
theorem wellFormed : Circuit.valid Solution.circuit Solution.outputWires = true := Solution.well_formed
theorem andBudget : Circuit.andCount Solution.circuit ≤ 96 := Solution.and_budget
theorem gateBudget : Solution.circuit.length ≤ 490 := Solution.gate_budget
end SubmissionAudit
open Lean Elab Command in
run_cmd do
  let names := #[``SubmissionAudit.sameGates, ``SubmissionAudit.sameOutputs,
    ``SubmissionAudit.correct, ``SubmissionAudit.wellFormed,
    ``SubmissionAudit.andBudget, ``SubmissionAudit.gateBudget]
  let allowed := #[``propext, ``Classical.choice, ``Quot.sound]
  for name in names do
    let axioms ← Lean.collectAxioms name
    for axiomName in axioms do
      unless allowed.contains axiomName do
        throwError "forbidden axiom {axiomName} in {name}"
    logInfo m!"kernel audited {name}: {axioms}"
""".replace("GATES", literal).replace("OUTPUTS", outputs).replace("SubmissionAudit", namespace)
