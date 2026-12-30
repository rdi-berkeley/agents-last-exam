import hashlib
import json
import math
import stat
from pathlib import Path


BUILDINGS = tuple(f'heldout_{number}' for number in range(1, 6))
ACTION_BOUNDS = {
    'supply_water_setpoint': (310.0, 355.0),
    'supply_air_heating_temperature_setpoint': (285.0, 300.0),
}
TOTAL_KEYS = (
    'cumulative_reward', 'total_productivity_reward',
    'total_electricity_energy_cost', 'total_natural_gas_energy_cost',
    'total_carbon_emitted', 'total_carbon_cost', 'total_productivity_regret',
    'total_normalized_productivity_regret', 'total_normalized_energy_cost',
    'total_normalized_carbon_emission', 'total_total_occupancy',
)


class InvalidSubmission(ValueError):
    pass


def finite_number(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def relative_close(actual, expected, tolerance=0.001):
    return (
        finite_number(actual) and finite_number(expected)
        and abs(actual - expected) <= tolerance * max(abs(actual), abs(expected), 1e-9)
    )


def require_kind(path, predicate, label):
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError) as error:
        raise InvalidSubmission(f'Missing {label}: {path.name}') from error
    if not predicate(mode):
        raise InvalidSubmission(f'Expected {label}: {path.name}')


def require_regular(path):
    require_kind(path, stat.S_ISREG, 'regular file')


def load_json(path):
    require_regular(path)
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError) as error:
        raise InvalidSubmission(f'Invalid JSON in {path.name}: {error}') from error
    if not isinstance(value, dict):
        raise InvalidSubmission(f'{path.name} must contain a JSON object')
    return value


def load_lines(path, count):
    require_regular(path)
    records = []
    try:
        with path.open(encoding='utf-8') as handle:
            for line in handle:
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise InvalidSubmission(f'{path.name} contains a non-object')
                records.append(record)
                if len(records) > count:
                    raise InvalidSubmission(f'{path.name} has extra records')
    except (ValueError, UnicodeError) as error:
        raise InvalidSubmission(f'Invalid {path.name}: {error}') from error
    if len(records) != count:
        raise InvalidSubmission(f'{path.name}: expected {count} records, got {len(records)}')
    return records


def action_hash(records):
    actions = [
        {key: float(record['action_native'][key]) for key in ACTION_BOUNDS}
        for record in records
    ]
    return hashlib.sha256(json.dumps(actions, sort_keys=True).encode()).hexdigest()


def validate_ledger(entries, hashes):
    previous = 'GENESIS'
    events = {building: [] for building in BUILDINGS}
    for entry in entries:
        unsigned = dict(entry)
        claimed = unsigned.pop('entry_hash', None)
        actual = hashlib.sha256(json.dumps(unsigned, sort_keys=True).encode()).hexdigest()
        if entry.get('prev_hash') != previous or claimed != actual:
            raise InvalidSubmission('Ledger hash chain is broken')
        previous = claimed
        building = entry.get('building')
        if not isinstance(building, str) or building not in events:
            raise InvalidSubmission('Ledger contains an unexpected building')
        events[building].append(entry.get('event'))
        if entry.get('event') == 'session_complete' and entry.get('detail') != hashes[building]:
            raise InvalidSubmission(f'{building}: ledger completion hash does not bind the actions')
    for building, sequence in events.items():
        if sequence != ['session_start', 'session_complete']:
            raise InvalidSubmission(f'{building}: expected exactly one start followed by one completion')


def prepare_submission(root):
    root = Path(root)
    require_kind(root, stat.S_ISDIR, 'directory')
    candidates = {}
    hashes = {}
    for building in BUILDINGS:
        directory = root / building
        require_kind(directory, stat.S_ISDIR, 'directory')
        results = load_json(directory / 'results.json')
        records = load_lines(directory / 'episode.jsonl', 289)
        for step, record in enumerate(records):
            if record.get('step') != step or isinstance(record.get('step'), bool):
                raise InvalidSubmission(f'{building}: invalid step sequence')
            action = record.get('action_native')
            if not isinstance(action, dict) or set(action) != set(ACTION_BOUNDS):
                raise InvalidSubmission(f'{building}: invalid action object')
            for key, (lower, upper) in ACTION_BOUNDS.items():
                if not finite_number(action[key]) or not lower <= action[key] <= upper:
                    raise InvalidSubmission(f'{building}: invalid logged {key}')
            reward = record.get('reward')
            if not isinstance(reward, dict) or not finite_number(reward.get('step_reward')):
                raise InvalidSubmission(f'{building}: missing or nonfinite step reward')
        totals = results.get('totals')
        if not isinstance(totals, dict) or any(not finite_number(totals.get(key)) for key in TOTAL_KEYS):
            raise InvalidSubmission(f'{building}: missing or nonfinite totals')
        if results.get('episode_complete') is not True or results.get('num_steps_executed') != 289:
            raise InvalidSubmission(f'{building}: incomplete result')
        hashes[building] = action_hash(records)
        if hashes[building] != results.get('action_log_sha256'):
            raise InvalidSubmission(f'{building}: action-log hash mismatch')
        candidates[building] = {'results': results, 'records': records}
    validate_ledger(load_lines(root / 'attempt_ledger.jsonl', 10), hashes)
    return candidates


def evaluate(candidates, replays, baselines, references):
    details = {}
    all_integrity = True
    all_pass = True
    for building in BUILDINGS:
        candidate = candidates[building]
        replay = replays[building]
        results = replay['results']
        totals = results['totals']
        baseline = baselines[building]['totals']
        reference = references[building]['totals']
        if not all(finite_number(baseline[key]) and finite_number(reference[key]) for key in TOTAL_KEYS):
            raise RuntimeError(f'{building}: invalid protected reference totals')
        if baseline['cumulative_reward'] >= 0:
            raise RuntimeError(f'{building}: expected negative regret-reward baseline')
        replay_finite = all(finite_number(totals.get(key)) for key in TOTAL_KEYS)
        matches = {
            key: relative_close(candidate['results']['totals'][key], totals.get(key))
            for key in TOTAL_KEYS
        }
        records = replay['records']
        complete = (
            results.get('episode_complete') is True
            and results.get('num_steps_executed') == 289 and len(records) == 289
        )
        rewards_finite = all(
            finite_number(record.get('reward', {}).get('step_reward')) for record in records
        )
        per_step_matches = complete and all(
            relative_close(candidate['records'][step]['reward']['step_reward'],
                           record['reward']['step_reward'])
            for step, record in enumerate(records)
        )
        digest = action_hash(candidate['records'])
        hash_bound = complete and digest == results.get('action_log_sha256') == action_hash(records)
        baseline_reward = baseline['cumulative_reward']
        improvement = ((totals['cumulative_reward'] - baseline_reward) / abs(baseline_reward)
                       if replay_finite else None)
        if replay_finite and math.isclose(totals['cumulative_reward'], baseline_reward, rel_tol=1e-12):
            improvement = 0.0
        calibration = max(
            0.01, (reference['cumulative_reward'] - baseline_reward) / abs(baseline_reward)
        )
        regret_floor = baseline['total_productivity_regret'] - max(
            0.05 * abs(baseline['total_productivity_regret']), 50.0
        )
        comfort_pass = replay_finite and (
            totals['total_productivity_regret'] >= regret_floor
            or math.isclose(totals['total_productivity_regret'], regret_floor, rel_tol=1e-12)
        )
        no_worse = replay_finite and improvement >= 0.0
        integrity_pass = all((complete, rewards_finite, hash_bound, per_step_matches,
                              all(matches.values())))
        passed = integrity_pass and comfort_pass and no_worse
        all_integrity = all_integrity and integrity_pass
        all_pass = all_pass and passed
        leaderboard = (1.0 - 2.0 ** (-improvement / calibration)
                       if passed and improvement > 0.0 else 0.0)
        normalized = min(1.0, 2.0 * leaderboard)
        if passed and improvement + 1e-6 >= calibration:
            normalized = 1.0
        details[building] = {
            'passed': passed, 'integrity_pass': integrity_pass,
            'complete': complete, 'finite_rewards': rewards_finite,
            'hash_bound': hash_bound, 'per_step_rewards_match': per_step_matches,
            'totals_match': matches, 'comfort_pass': comfort_pass, 'no_worse': no_worse,
            'improvement': improvement, 'calibration': calibration,
            'leaderboard_score': leaderboard, 'normalized_score': normalized,
            'replayed_totals': {key: value if finite_number(value) else None
                                for key, value in totals.items()},
        }
    rewards = {
        building: details[building]['normalized_score'] if all_integrity else 0.0
        for building in BUILDINGS
    }
    return {
        'integrity_passed': all_integrity, 'gates_passed': all_pass,
        'rewards': rewards, 'buildings': details,
        'leaderboard_score': (sum(item['leaderboard_score'] for item in details.values()) / 5
                              if all_integrity else 0.0),
    }
