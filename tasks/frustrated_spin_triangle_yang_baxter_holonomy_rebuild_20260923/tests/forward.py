"""Forward calculation for the pulse-control model in calculus.md."""

from __future__ import annotations

import argparse
import json
import math
import stat
from pathlib import Path

import numpy as np

SCENARIO_IDS = tuple(f"S{index}" for index in range(1, 13))
BONDS = ("12", "23", "31")
MATRIX_KEYS = ("H_drift", *(f"H_ex_{bond}" for bond in BONDS),
               *(f"H_leak_{bond}" for bond in BONDS), "E_noise", "U_target")
TOLERANCE = 1e-8
PAULIS = np.array([[[1, 0], [0, 1]], [[0, 1], [1, 0]],
                   [[0, -1j], [1j, 0]], [[1, 0], [0, -1]]], dtype=complex)
CHANNEL_PAIRS = tuple((left, right) for left in range(10) for right in range(left, 10))


class CandidateError(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CandidateError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise CandidateError(f"invalid JSON constant: {value}")


def read_candidate(path, limit):
    try:
        metadata = path.lstat()
    except FileNotFoundError as error:
        raise CandidateError(f"missing file: {path.name}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise CandidateError(f"{path.name} must be a regular file, not a link")
    if metadata.st_size > limit:
        raise CandidateError(f"{path.name} exceeds {limit} bytes")
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise CandidateError(f"{path.name} is not UTF-8") from error


def load_answers(path):
    text = read_candidate(path, 2 * 1024 * 1024)
    try:
        answers = json.loads(text, object_pairs_hook=unique_object,
                             parse_constant=invalid_constant)
    except (ValueError, RecursionError) as error:
        raise CandidateError(f"invalid answers JSON: {error}") from error
    if not isinstance(answers, dict):
        raise CandidateError("answers.json must be an object")
    return answers


def numeric(value, label):
    if type(value) not in (int, float):
        raise CandidateError(f"{label} must be a JSON number")
    try:
        number = float(value)
    except OverflowError as error:
        raise CandidateError(f"{label} is outside finite numeric range") from error
    if not math.isfinite(number):
        raise CandidateError(f"{label} must be finite")
    return number


def vector(value, length, label):
    if not isinstance(value, list) or len(value) != length:
        raise CandidateError(f"{label} must be an array of length {length}")
    return [numeric(item, label) for item in value]


def decode_controls(answer):
    if not isinstance(answer, dict):
        raise CandidateError("scenario answer must be an object")
    calibration = vector(answer.get("frame_calibration"), 9, "frame_calibration")
    if any(abs(angle) > 1e6 for angle in calibration):
        raise CandidateError("calibration angle outside [-1e6,1e6]")
    amplitudes = vector(answer.get("bond_amplitudes"), 3, "bond_amplitudes")
    if any(not 0 <= magnitude <= 0.25 for magnitude in amplitudes):
        raise CandidateError("amplitude outside [0,0.25]")
    pulses = answer.get("pulses")
    if not isinstance(pulses, list) or not 2 <= len(pulses) <= 96:
        raise CandidateError("pulses must contain 2 to 96 segments")
    decoded = []
    for index, pulse in enumerate(pulses):
        if not isinstance(pulse, dict):
            raise CandidateError(f"pulse {index} must be an object")
        codes = pulse.get("frame_codes")
        if (not isinstance(codes, list) or len(codes) != 3
                or any(type(code) is not int or code not in range(4) for code in codes)):
            raise CandidateError(f"pulse {index}: frame_codes must be three integers 0..3")
        drives = vector(pulse.get("bond_drives"), 3, f"pulse {index} bond_drives")
        duration = numeric(pulse.get("duration"), f"pulse {index} duration")
        if duration != 0.25:
            raise CandidateError(f"pulse {index}: duration must equal 0.25")
        if sum(drive != 0 for drive in drives) > 1:
            raise CandidateError(f"pulse {index}: at most one bond may be active")
        if any(drive != 0 and abs(drive) != amplitude
               for drive, amplitude in zip(drives, amplitudes)):
            raise CandidateError(f"pulse {index}: drive must use its shared magnitude")
        decoded.append((tuple(codes), np.array(drives), duration))
    actions = [sum(abs(drives[bond]) * duration for _, drives, duration in decoded)
               for bond in range(3)]
    if any(action < 0.05 for action in actions):
        raise CandidateError(f"each bond needs action >= 0.05; got {actions}")
    return calibration, decoded, actions


def tensor(factors):
    return np.kron(np.kron(factors[0], factors[1]), factors[2])


def u3(theta, phi, lam):
    cosine, sine = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([[cosine, -np.exp(1j * lam) * sine],
                     [np.exp(1j * phi) * sine, np.exp(1j * (phi + lam)) * cosine]])


def load_scenarios(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or set(raw) != set(SCENARIO_IDS):
        raise ValueError("canonical scenario IDs are invalid")
    scenarios = {}
    for scenario_id in SCENARIO_IDS:
        scenario = raw[scenario_id]
        if scenario["scenario_id"] != scenario_id:
            raise ValueError("canonical scenario identity mismatch")
        decoded = {}
        for key in MATRIX_KEYS:
            pairs = np.asarray(scenario[key], dtype=float)
            if pairs.shape != (8, 8, 2) or not np.isfinite(pairs).all():
                raise ValueError(f"invalid canonical matrix {scenario_id}/{key}")
            matrix = pairs[:, :, 0] + 1j * pairs[:, :, 1]
            if key == "U_target":
                residual = matrix.conj().T @ matrix - np.eye(8)
            else:
                residual = matrix.conj().T - matrix
            if np.linalg.norm(residual) > 1e-10:
                raise ValueError(f"invalid canonical operator {scenario_id}/{key}")
            decoded[key] = matrix
        scenarios[scenario_id] = decoded
    return scenarios


def noise_coefficients(sequence):
    first = np.zeros((10, 8, 8), dtype=complex)
    second = np.zeros((55, 8, 8), dtype=complex)
    left = np.array([pair[0] for pair in CHANNEL_PAIRS])
    right = np.array([pair[1] for pair in CHANNEL_PAIRS])
    mixed = left != right
    for current in sequence:
        delta = current[left] @ first[right] - first[right] @ current[left]
        delta[mixed] += (current[right[mixed]] @ first[left[mixed]]
                         - first[left[mixed]] @ current[right[mixed]])
        second += 0.5 * delta
        first += current
    return first, second


def physical_metrics(scenario, calibration, pulses):
    sites = [u3(*calibration[offset:offset + 3]) for offset in (0, 3, 6)]
    channels = [scenario["E_noise"]]
    for site in range(3):
        for pauli in PAULIS[1:]:
            factors = [PAULIS[0]] * 3
            factors[site] = pauli
            channels.append(tensor(factors))
    channels = np.array(channels)
    exchange = np.array([scenario[f"H_ex_{bond}"] for bond in BONDS])
    leaks = np.array([scenario[f"H_leak_{bond}"] for bond in BONDS])
    total = np.eye(8, dtype=complex)
    integrated = np.zeros((3, 8, 8), dtype=complex)
    sequence = []
    frames = {}
    propagators = {}
    for codes, drives, duration in pulses:
        if codes not in frames:
            frame = tensor([site @ PAULIS[code] for site, code in zip(sites, codes)])
            adjoint = frame.conj().T
            frames[codes] = (frame, adjoint, duration * (adjoint @ channels @ frame))
        frame, adjoint, noise = frames[codes]
        sequence.append(noise)
        integrated += duration * drives[:, None, None] * (adjoint @ leaks @ frame)
        key = codes, tuple(drives)
        if key not in propagators:
            hamiltonian = scenario["H_drift"] + np.einsum("b,bij->ij", drives, exchange)
            values, vectors = np.linalg.eigh(adjoint @ hamiltonian @ frame)
            propagators[key] = (vectors * np.exp(-1j * duration * values)) @ vectors.conj().T
        total = propagators[key] @ total
    first, second = noise_coefficients(sequence)
    overlap = np.trace(scenario["U_target"].conj().T @ total)
    leakage_norms = np.linalg.norm(integrated, axis=(1, 2)).tolist()
    first_norms = np.linalg.norm(first, axis=(1, 2)).tolist()
    second_norms = np.linalg.norm(second, axis=(1, 2)).tolist()
    metrics = {"infidelity": float(abs(1 - abs(overlap) ** 2 / 64)),
               "leakage": max(leakage_norms), "omega_1": max(first_norms),
               "omega_2": max(second_norms), "leakage_norms": leakage_norms,
               "first_order_norms": first_norms, "second_order_norms": second_norms}
    if not np.isfinite([metrics[name] for name in
                        ("infidelity", "leakage", "omega_1", "omega_2")]).all():
        raise ArithmeticError("nonfinite forward calculation for bounded controls")
    return metrics


def evaluate_scenario(scenario, answer):
    try:
        calibration, pulses, actions = decode_controls(answer)
    except CandidateError as error:
        return {"valid": False, "controls_valid": False, "message": str(error)}
    metrics = physical_metrics(scenario, calibration, pulses)
    valid = all(metrics[name] <= TOLERANCE
                for name in ("infidelity", "leakage", "omega_1", "omega_2"))
    return {"valid": valid, "controls_valid": True, "bond_actions": actions,
            "metrics": metrics, "message": "all conditions met" if valid else "physical residual exceeds tolerance"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers", type=Path, required=True)
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).with_name("scenarios.json"))
    args = parser.parse_args()
    scenarios = load_scenarios(args.scenarios)
    try:
        answers = load_answers(args.answers)
    except CandidateError as error:
        print(json.dumps({"all_pass": False, "error": str(error)}, indent=2))
        return 1
    results = {name: evaluate_scenario(scenario, answers.get(name))
               for name, scenario in scenarios.items()}
    complete = all(result["valid"] for result in results.values())
    print(json.dumps({"all_pass": complete, "results": results}, indent=2, allow_nan=False))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
