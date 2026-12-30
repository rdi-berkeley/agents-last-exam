FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN python3 -m pip install --no-cache-dir uv==0.12.17 numpy==2.5.2
ENV UV_PYTHON_INSTALL_DIR=/opt/hydrocel-python
RUN python3 -m uv python install 3.13.12 --no-cache      && python3 -m uv venv --python 3.13.12 /opt/hydrocel --no-cache
COPY requirements.txt /opt/hydrocel-requirements.txt
RUN python3 -m uv pip install --python /opt/hydrocel/bin/python --no-cache -r /opt/hydrocel-requirements.txt      && /opt/hydrocel/bin/python -c "import sys, numpy, scipy, mne, plyfile, trimesh, numba, cv2, sklearn, matplotlib, pandas, PIL; assert sys.version_info[:3] == (3,13,12); assert (numpy.__version__, scipy.__version__, mne.__version__) == ('2.5.2','1.18.0','1.12.1'); assert len(mne.channels.make_standard_montage('GSN-HydroCel-256').ch_names) >= 256"      && /opt/hydrocel/bin/python -m pip freeze > /opt/hydrocel-installed.txt
COPY assets/dossier/ /home/user/dossier/
RUN chmod -R a+rX /home/user/dossier      && mkdir -p /home/user/output      && chown user:user /home/user/output
