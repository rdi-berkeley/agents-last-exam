FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY requirements.txt /opt/dancetrack-requirements.txt
RUN python3 -m pip install --no-cache-dir torch==2.5.1+cpu torchvision==0.20.1+cpu --index-url https://download.pytorch.org/whl/cpu      && python3 -m pip install --no-cache-dir -r /opt/dancetrack-requirements.txt      && python3 -c 'import sys, torch, torchvision, ultralytics, numpy, scipy, PIL, cv2, lap, filterpy; assert sys.version_info >= (3, 12); assert torch.version.cuda is None'
COPY assets/models/ /home/user/models/
COPY ["assets/model_catalog.md", "/home/user/models/README.md"]
COPY ["assets/models.sha256", "/home/user/models/checksums.sha256"]
RUN cd /home/user/models && sha256sum --strict -c checksums.sha256
COPY assets/frames.tar /opt/dancetrack-frames.tar
COPY assets/inputs.sha256 /opt/dancetrack-inputs.sha256
RUN mkdir -p /home/user/data /home/user/submission      && tar -xf /opt/dancetrack-frames.tar -C /home/user/data      && cd /home/user/data && sha256sum --quiet -c /opt/dancetrack-inputs.sha256      && test "$(find val -type f -name '*.jpg' | wc -l)" -eq 4915      && test "$(find val -type f -name seqinfo.ini | wc -l)" -eq 5      && test "$(find val -type f | wc -l)" -eq 4920      && test -z "$(find val -type d -name gt -print)"      && rm /opt/dancetrack-frames.tar /opt/dancetrack-inputs.sha256      && chown -R user:user /home/user/data /home/user/submission /home/user/models
ENV YOLO_AUTOINSTALL=false OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 MKL_NUM_THREADS=4
