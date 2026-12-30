FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY assets/python311.tar.gz /opt/mandrel-build/python311.tar.gz
COPY assets/wheels /opt/mandrel-build/wheels
COPY assets/input_materials /home/user/input_materials
RUN mkdir -p /opt/mandrel /home/user/runtime_env /home/user/base/output/mandrel      && tar -xzf /opt/mandrel-build/python311.tar.gz -C /opt/mandrel      && /opt/mandrel/bin/python3 -m pip install --break-system-packages --no-index --no-cache-dir --no-deps --require-hashes         --find-links=/opt/mandrel-build/wheels -r /home/user/input_materials/runtime_env/requirements.lock      && ln -s /opt/mandrel/bin/python3 /usr/local/bin/python3.11      && cp /home/user/input_materials/runtime_env/requirements.lock /home/user/runtime_env/requirements.lock      && chown -R user:user /home/user/input_materials /home/user/runtime_env /home/user/base      && rm -rf /opt/mandrel-build      && /opt/mandrel/bin/python3 -c 'import sys, numpy, scipy, shapely, trimesh, manifold3d, networkx, mapbox_earcut; assert sys.version_info[:2] == (3,11)'      && python3 -c 'import sys, ctypes; assert sys.version_info >= (3,12); ctypes.CDLL("libseccomp.so.2")'
WORKDIR /home/user
