FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
COPY requirements.txt /opt/chem-requirements.txt
COPY smoke.py /opt/chem-smoke.py
COPY install.sh /opt/chem-install.sh
COPY python-wrapper.sh /opt/chem-python-wrapper
RUN bash /opt/chem-install.sh > /opt/chem-install.log 2>&1      || { tail -n 15 /opt/chem-install.log; exit 1; }

COPY assets/ /home/user/workspace/
RUN chown -R root:root /home/user/workspace      && chmod 755 /home/user/workspace      && chmod 444 /home/user/workspace/cases.csv /home/user/workspace/TASK.md /home/user/workspace/ENVIRONMENT.md /home/user/workspace/ATTRIBUTION.md      && chown -R user:user /home/user/workspace/output      && chmod 755 /home/user/workspace/output
WORKDIR /home/user/workspace
