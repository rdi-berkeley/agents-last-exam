FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY assets/participant.zip /opt/pisa-participant.zip
RUN python3 -c 'import sys; assert sys.version_info >= (3, 12)'      && mkdir -p /home/user/input /home/user/output      && python3 -m zipfile -e /opt/pisa-participant.zip /home/user/input      && rm /opt/pisa-participant.zip      && chown -R user:user /home/user/input /home/user/output

COPY ["assets/INSTRUCTIONS.md", "/home/user/input/INSTRUCTIONS.md"]
RUN python3 -c 'import json; from pathlib import Path; path = Path("/home/user/input/task.json"); data = json.loads(path.read_text()); data["primary_score"] = "complete-document exact AI-word attribution accuracy"; path.write_text(json.dumps(data, indent=2) + "\n")'
