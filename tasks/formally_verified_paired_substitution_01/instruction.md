# Implement and formally verify a compact Boolean substitution circuit

A hardware team has a fixed eight-input, sixteen-output substitution function
specified by all 256 entries in `/home/user/input/truth_table.json`. Implement that
exact function as a combinational Boolean circuit suitable for a backend where
nonlinear gates are expensive. No decomposition or existing implementation is supplied.

The circuit has eight Boolean inputs and sixteen Boolean outputs, both ordered
least-significant bit first. Use only two-input XOR, two-input AND and one-input
NOT gates. The entire circuit must contain **at most 96 AND gates and at most 490
gates in total**, including unused gates. Fanout and wiring are free. Every gate
must read only input wires or earlier gate outputs. No lookup tables, multiplexers,
conditional expressions, arithmetic primitives, opaque external calls or additional
input-dependent state may be counted as free operations.

The sixteen output bits represent two byte substitutions of the same input.
Synthesize one shared circuit; both budgets apply to the whole circuit, not to each
byte independently. There is at least one implementation within these budgets.
You do not need to establish a global minimum. There is no preferred architecture
or required synthesis algorithm; any exact circuit meeting both budgets is correct.

## Deliverables

Place all deliverables in `/home/user/output/`:

- `circuit.json`, following `/home/user/input/circuit_format.txt` exactly.
- `Solution.lean`, plus all local helper source modules needed to compile it.
  Import the unchanged `CircuitSpec` module. In namespace `Solution`, define
  `circuit : List Circuit.Gate` and `outputWires : List Nat` and provide all four
  declarations with the types specified in `circuit_format.txt`: `correct`,
  `well_formed`, `and_budget`, and `gate_budget`. Prove correctness for every
  `x : Fin 256` against the fixed `Circuit.evaluate` and `Circuit.truthTable`.
- `CHECKING.md`, with reproducible instructions for checking the proof using
  Lean 4.19.0, including how to build any helper modules from source.
- If you use external synthesis tools, `tool_versions.txt` identifying their
  versions. If you use none, you may state that instead.

The Lean circuit must be the same ordered circuit as `circuit.json`, including
ordered output indices. For a NOT gate, Lean's unused `right` field may be any
natural number. Supply a complete kernel-checked proof: no missing proofs, `sorry`,
admitted assumptions, new axioms, unsafe evaluation shortcuts, or `native_decide`.
Standard logical axioms supplied by Lean are allowed; final declarations must not
depend on `sorryAx` or `Lean.ofReduceBool`. Helper lemmas and verified traces are
allowed; unchecked traces are not proofs. Do not modify `CircuitSpec.lean` or
replace the target function. Your final circuit and proof must be self-contained;
compiled binaries alone are not a substitute for source.

Define `circuit` and `outputWires` as kernel-reducible data so their ordered
contents can be checked without trusted evaluation; literal lists are not required.
This does not restrict the representation of your proofs or helper lemmas.

## Environment

Linux, 4 CPU cores and 16 GiB RAM; network access is disabled. Lean 4.19.0 and Lake
are on `PATH`. Mathlib at commit
`c44e0c8ee63ca166450922a373c7409c5d26b00b` is installed at `/opt/mathlib` with its
dependencies and compiled libraries. Python 3.13.12, Git, and a C/C++ compiler are
available. The fixed specification and table are in `/home/user/input`.

`LEAN_PATH` already includes the installed Mathlib libraries and the compiled
unchanged `CircuitSpec`. From `/home/user/output`, use
`LEAN_PATH=".:$LEAN_PATH" lean -o Module.olean Module.lean` to build a local module
after its imported local dependencies. Your checking instructions should identify
the appropriate dependency order or supply a build command. Deliver only regular
files/directories, not symbolic links. Unrelated scratch work can stay outside
`output/`.
