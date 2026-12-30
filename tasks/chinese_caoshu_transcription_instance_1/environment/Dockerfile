FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY assets/input/ /home/user/input/
RUN python3 -c 'import sys; from pathlib import Path; from PIL import Image; assert sys.version_info >= (3, 12); inputs = Path("/home/user/input"); assert {path.name for path in inputs.iterdir()} == {f"{index:03}.png" for index in range(1, 17)}; [Image.open(path).verify() for path in inputs.iterdir()]'      && command -v eog      && chmod 0555 /home/user/input      && chmod 0444 /home/user/input/*.png      && install -d -o user -g user -m 0755 /home/user/output
