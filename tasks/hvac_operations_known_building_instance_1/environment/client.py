import argparse
import json
import socket
import sys


def dryrun():
    name = "task1_building"
    print(json.dumps({"type": "building_start", "building": name,
                      "index": 1, "count": 1, "dryrun": True}), flush=True)
    previous = {}
    for step in range(289):
        observation = {
            "type": "observation", "building": name, "step": step,
            "num_steps": 289, "sim_time_utc": "2023-01-01T08:00:00+00:00",
            "sim_time_local": "2023-01-01T00:00:00-08:00",
            "local_day_of_week": 6, "local_hour": (step * 5 / 60) % 24,
            "summary": {
                "outside_air_temperature": 278.0,
                "supply_air_temperature": 290.0,
                "supply_water_temperature": 330.0,
                "zone_air_temperatures": {
                    f"zone_{number:03d}": 293.0 for number in range(1, 127)
                },
                "zone_heating_setpoint": 289.0, "zone_cooling_setpoint": 298.0,
                "num_occupants": 0.0, "comfort_mode_now": False,
            },
            "telemetry": {},
        }
        if step:
            observation["previous_step_reward"] = {
                "step_reward": -0.02, "electricity_energy_cost": 0.1,
                "natural_gas_energy_cost": 0.1, "carbon_emitted": 0.1,
                "productivity_regret": 0.0, "productivity_reward": 0.0,
                "total_occupancy": 0.0,
            }
        print(json.dumps(observation), flush=True)
        action = json.loads(sys.stdin.readline())
        if not isinstance(action, dict):
            raise ValueError("Action must be a JSON object")
        previous.update(action)
        for key in ("supply_water_setpoint", "supply_air_heating_temperature_setpoint"):
            if key not in previous:
                raise ValueError(f"First action must include {key}")
    print(json.dumps({"type": "building_end", "building": name, "dryrun": True}), flush=True)
    print(json.dumps({"type": "evaluation_end", "dryrun": True}), flush=True)


def live():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect("/run/hvac/control.sock")
        with connection.makefile("rb") as reader:
            for line in reader:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
                message = json.loads(line)
                if message.get("type") == "error":
                    return 1
                if message.get("type") == "observation":
                    action = sys.stdin.buffer.readline()
                    if not action:
                        return 1
                    connection.sendall(action)
                if message.get("type") == "evaluation_end":
                    return 0
    print("Runner disconnected before evaluation_end; inspect the attempt ledger.", file=sys.stderr)
    return 1


def main():
    parser = argparse.ArgumentParser(description="Single-attempt HVAC JSONL operator interface")
    parser.add_argument("--mode", choices=("interactive", "dryrun"), default="interactive")
    args = parser.parse_args()
    if args.mode == "dryrun":
        dryrun()
        return 0
    return live()


if __name__ == "__main__":
    raise SystemExit(main())
