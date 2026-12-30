import json
from pathlib import Path
import subprocess


def main():
    records = [json.loads(line) for line in Path("assets/episode.jsonl").read_text().splitlines() if line.strip()]
    assert len(records) == 289
    process = subprocess.Popen(
        ["/opt/hvac-venv/bin/python", "/home/user/hvac/ale_benchmark/run_evaluation.py"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
    )
    completed = False
    for line in process.stdout:
        message = json.loads(line)
        if message["type"] == "observation":
            step = message["step"]
            assert records[step]["step"] == step
            process.stdin.write(json.dumps(records[step]["action_native"]) + "\n")
            process.stdin.flush()
            if step % 24 == 0:
                print(f"Oracle live step {step}/289", flush=True)
        elif message["type"] == "evaluation_end":
            completed = True
        elif message["type"] == "error":
            raise RuntimeError(message["message"])
    assert process.wait() == 0 and completed
    assert Path("/home/hvac/submission/task1_building/results.json").is_file()


if __name__ == "__main__":
    main()
