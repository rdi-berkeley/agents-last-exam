FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update      && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends dssp      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==2.2.6 biopython==1.85 matplotlib==3.10.3      && python3 -c 'import sys, numpy, Bio, matplotlib; assert sys.version_info >= (3, 12)'      && mkdssp --version
COPY assets/pore_assembly.pdb /home/user/pore_assembly.pdb
RUN chmod 0444 /home/user/pore_assembly.pdb      && install -d -o user -g user -m 0755 /home/user/output      && chown -R user:user /home/user/.config/matplotlib
