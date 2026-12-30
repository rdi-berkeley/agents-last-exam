from pathlib import Path

import mido


def main():
    output = Path("/home/user/output")
    output.mkdir(exist_ok=True)
    for source in sorted(Path("assets/ground_truth").glob("track_*.mid")):
        midi = mido.MidiFile(source)
        midi.save(output / source.name)


if __name__ == "__main__":
    main()
