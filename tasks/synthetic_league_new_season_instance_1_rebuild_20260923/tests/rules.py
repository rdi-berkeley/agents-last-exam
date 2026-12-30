import itertools
import json
import stat
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path


TEAM_COUNT = 16
ROUND_COUNT = 30
GAME_COUNT = 240
MAX_BYTES = 2_000_000
QUALITY_TARGET = 141
FAMILIES = {"CA1", "CA2", "CA3", "CA4", "BR1", "BR2"}


class InvalidSchedule(ValueError):
    pass


def id_set(text):
    return {int(value) for value in text.split(";") if value}


def load_season(path):
    root = ET.parse(path).getroot()
    teams = root.findall("Resources/Teams/team")
    slots = root.findall("Resources/Slots/slot")
    if {int(team.attrib["id"]) for team in teams} != set(range(TEAM_COUNT)):
        raise ValueError("Instance must define teams 0 through 15")
    if {int(slot.attrib["id"]) for slot in slots} != set(range(ROUND_COUNT)):
        raise ValueError("Instance must define rounds 0 through 29")
    groups = root.find("Constraints")
    if groups is None or sum(len(group) for group in groups) != 246:
        raise ValueError("Instance must define all 246 restrictions")
    for group in groups:
        for constraint in group:
            if constraint.tag not in FAMILIES or constraint.attrib["type"] != "HARD":
                raise ValueError("Unsupported instance restriction")
    return root


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidSchedule("Duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(value):
    raise InvalidSchedule(f"Non-finite JSON number: {value}")


def read_games(path):
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        raise InvalidSchedule("Required schedule file is missing") from error
    if not stat.S_ISREG(info.st_mode):
        raise InvalidSchedule("Schedule must be a regular file, not a link or directory")
    if info.st_size > MAX_BYTES:
        raise InvalidSchedule("Schedule exceeds 2,000,000 bytes")
    with path.open("rb") as handle:
        contents = handle.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES:
        raise InvalidSchedule("Schedule exceeds 2,000,000 bytes")
    try:
        data = json.loads(
            contents.decode("utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
            parse_float=str,
        )
    except (ValueError, RecursionError) as error:
        raise InvalidSchedule(f"Invalid UTF-8 JSON: {error}") from error
    if not isinstance(data, dict) or "games" not in data:
        raise InvalidSchedule("JSON root must be an object with a games array")
    games = data["games"]
    if not isinstance(games, list) or len(games) != GAME_COUNT:
        raise InvalidSchedule("games must be an array of exactly 240 games")
    if any(
        not isinstance(game, list)
        or len(game) != 3
        or any(type(value) is not int for value in game)
        for game in games
    ):
        raise InvalidSchedule("Each game must be three JSON integers [home, away, round]")
    if any(
        not (0 <= home < TEAM_COUNT and 0 <= away < TEAM_COUNT and home != away)
        or not 0 <= slot < ROUND_COUNT
        for home, away, slot in games
    ):
        raise InvalidSchedule("Invalid team/round ID or self-match")
    return games


def home_table(games):
    table = [[0] * ROUND_COUNT for team in range(TEAM_COUNT)]
    for home, away, slot in games:
        table[home][slot] += 1
    return table


def game_count(games, first, second, slots, mode):
    if mode not in {"H", "A", "HA"}:
        raise ValueError(f"Unknown game mode: {mode}")
    total = 0
    for home, away, slot in games:
        if slot in slots:
            if mode in {"H", "HA"}:
                total += home in first and away in second
            if mode in {"A", "HA"}:
                total += away in first and home in second
    return total


def break_count(homes, teams, slots, mode):
    if mode not in {"H", "A", "HA"}:
        raise ValueError(f"Unknown break mode: {mode}")
    return sum(
        homes[team][slot] == homes[team][slot - 1]
        and (mode == "HA" or homes[team][slot] == int(mode == "H"))
        for team in teams
        for slot in slots
        if slot > 0
    )


def constraint_counts(constraint, games, homes):
    attributes = constraint.attrib
    teams = id_set(attributes.get("teams", ""))
    slots = id_set(attributes.get("slots", ""))
    first = id_set(attributes.get("teams1", ""))
    second = id_set(attributes.get("teams2", ""))
    family = constraint.tag
    if family == "CA1":
        return [game_count(games, {team}, set(range(TEAM_COUNT)), slots, attributes["mode"]) for team in sorted(teams)]
    if family == "CA2":
        return [game_count(games, {team}, second, slots, attributes["mode1"]) for team in sorted(first)]
    if family == "CA3":
        length = int(attributes["intp"])
        return [
            game_count(games, {team}, second, range(start, start + length), attributes["mode1"])
            for team in sorted(first)
            for start in range(ROUND_COUNT - length + 1)
        ]
    if family == "CA4":
        if attributes["mode2"] not in {"GLOBAL", "EVERY"}:
            raise ValueError("Unknown CA4 aggregation")
        slot_groups = [slots] if attributes["mode2"] == "GLOBAL" else [{slot} for slot in sorted(slots)]
        return [game_count(games, first, second, group, attributes["mode1"]) for group in slot_groups]
    if family == "BR1":
        return [break_count(homes, {team}, slots, attributes["mode2"]) for team in sorted(teams)]
    if family == "BR2":
        return [break_count(homes, teams, slots, attributes["homeMode"])]
    raise ValueError(f"Unsupported constraint family: {family}")


def violation_units(constraint, games, homes):
    upper = int(constraint.attrib["intp" if constraint.tag.startswith("BR") else "max"])
    lower = int(constraint.attrib.get("min", "0"))
    return sum(
        max(0, lower - count) + max(0, count - upper)
        for count in constraint_counts(constraint, games, homes)
    )


def hard_errors(root, games):
    errors = []
    if len(set(map(tuple, games))) != GAME_COUNT:
        errors.append({"rule": "duplicate_games", "units": GAME_COUNT - len(set(map(tuple, games)))})
    pair_counts = Counter((home, away) for home, away, slot in games)
    pair_errors = sum(
        abs(pair_counts[home, away] - 1)
        for home in range(TEAM_COUNT)
        for away in range(TEAM_COUNT)
        if home != away
    )
    if pair_errors:
        errors.append({"rule": "directed_pair_coverage", "units": pair_errors})
    appearances = Counter((team, slot) for home, away, slot in games for team in (home, away))
    round_errors = sum(abs(appearances[team, slot] - 1) for team in range(TEAM_COUNT) for slot in range(ROUND_COUNT))
    if round_errors:
        errors.append({"rule": "team_round_conflict", "units": round_errors})
    phases = Counter((min(home, away), max(home, away), slot // 15) for home, away, slot in games)
    phase_errors = sum(
        abs(phases[first, second, half] - 1)
        for first, second in itertools.combinations(range(TEAM_COUNT), 2)
        for half in (0, 1)
    )
    if phase_errors:
        errors.append({"rule": "phase_pair_coverage", "units": phase_errors})
    homes = home_table(games)
    for group in root.find("Constraints"):
        for index, constraint in enumerate(group):
            units = violation_units(constraint, games, homes)
            if units:
                errors.append({"rule": f"{group.tag}/{constraint.tag}/{index}", "units": units})
    return errors


def preference_costs(games):
    prefixes = [list(itertools.accumulate(row)) for row in home_table(games)]
    fairness = sum(
        max(0, max(abs(first - second) for first, second in zip(prefixes[team], prefixes[other])) - 2)
        for team, other in itertools.combinations(range(TEAM_COUNT), 2)
    )
    meeting_rounds = {}
    for home, away, slot in games:
        meeting_rounds.setdefault(tuple(sorted((home, away))), []).append(slot)
    spacing = sum(max(0, 10 - (max(slots) - min(slots) - 1)) for slots in meeting_rounds.values())
    return fairness, spacing


def assess(path, root):
    try:
        games = read_games(path)
    except InvalidSchedule as error:
        return {"feasible": False, "format_error": str(error)}
    errors = hard_errors(root, games)
    if errors:
        return {"feasible": False, "hard_errors": errors}
    fairness, spacing = preference_costs(games)
    total = fairness + spacing
    return {
        "feasible": True,
        "home_balance": fairness,
        "return_spacing": spacing,
        "total_penalty": total,
        "quality_target_met": total <= QUALITY_TARGET,
    }
