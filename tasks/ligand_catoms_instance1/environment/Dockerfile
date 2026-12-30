FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY install.sh /opt/ligand-image/install.sh
RUN bash /opt/ligand-image/install.sh
COPY assets/ligands.csv /home/user/ligands.csv
COPY assets/ATTRIBUTION.md /home/user/ATTRIBUTION.md
COPY assets/TASK.md /home/user/TASK.md
COPY assets/predictions_template.csv /home/user/output/predictions_template.csv
COPY check_environment.py /opt/ligand-image/check_environment.py
RUN chown root:root /home/user/ligands.csv /home/user/TASK.md /home/user/ATTRIBUTION.md      && chmod 444 /home/user/ligands.csv /home/user/TASK.md /home/user/ATTRIBUTION.md      && chown -R user:user /home/user/output      && /opt/chemistry/bin/python /opt/ligand-image/check_environment.py
