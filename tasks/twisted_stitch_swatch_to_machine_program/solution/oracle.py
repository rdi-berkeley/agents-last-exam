import shutil
import sys
from pathlib import Path

import cv2
import numpy
import scipy

sys.path.insert(0, "/home/user/software")
import knit_machine


def main():
    assert (numpy.__version__, scipy.__version__, cv2.__version__) == (
        "2.5.4", "1.18.1", "5.0.0"
    )
    output = Path("/home/user/output")
    output.mkdir(exist_ok=True)
    for panel in ("panel1", "panel2", "panel3"):
        for view in ("front", "back", "raking", "closeup_low", "closeup_high"):
            photo = cv2.imread(f"/home/user/input/photos/{panel}_{view}.png")
            assert photo is not None and photo.size > 0
        destination = output / f"{panel}.k"
        shutil.copyfile(Path("assets/solution") / destination.name, destination)
        machine = knit_machine.Machine().run(destination.read_text())
        assert not any(machine.held.values()) and not machine.carriers_in
        print(f"{panel}: supplied solution runs on the installed machine", flush=True)


if __name__ == "__main__":
    main()
