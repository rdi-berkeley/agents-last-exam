# Base pinned to the exact image the Task was authored on (0.1.0 == the `latest` every build so far resolved to).
FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.0@sha256:d088f31d9e8eaecd1e14206e3115aae0eed0d19ede64281b3b9ca421e631309a
USER root
# input/offline_apt ships Ubuntu -dev packages that depend on exact versions of image libraries (libglib2.0-dev ->
# libglib2.0-0 (= 2.72.4-0ubuntu2.10), libobjc-11-dev -> gcc-11-base (= 11.4.0-1ubuntu1~22.04.3), lib32gcc-s1 ->
# gcc-12-base (= 12.3.0-1ubuntu1~22.04.3), ...). Installing from the moving Ubuntu archive pulls newer patch releases and
# makes the offline repository uninstallable, so the image build reads the archive as of the snapshot whose versions
# match input/offline_apt exactly. The original apt sources are restored afterwards.
ARG UBUNTU_SNAPSHOT=20260927T000000Z
RUN cp -p /etc/apt/sources.list /etc/apt/sources.list.orig \
 && sed -i -E "s#http://(archive|security)\.ubuntu\.com/ubuntu/?#https://snapshot.ubuntu.com/ubuntu/${UBUNTU_SNAPSHOT}/#" /etc/apt/sources.list \
 && ! grep -Eq '^deb .*(archive|security)\.ubuntu\.com' /etc/apt/sources.list
COPY install_ros.sh /opt/task-build/install_ros.sh
RUN PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin bash /opt/task-build/install_ros.sh
RUN test -s /home/user/.ros/rosdep/sources.cache/index && chown -R user:user /home/user/.ros
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv python3-pip libosmesa6 libglfw3 libegl1 libgl1 libglib2.0-0 unzip jq xvfb && rm -rf /var/lib/apt/lists/* \
 && mv /etc/apt/sources.list.orig /etc/apt/sources.list
COPY assets/inputs.zip /opt/task-build/inputs.zip
COPY install_inputs.py /opt/task-build/install_inputs.py
COPY public_descriptions.py /opt/task-build/public_descriptions.py
COPY ["assets/TASK.md", "/opt/task-build/TASK.md"]
COPY materialize_output.py /opt/task-build/materialize_output.py
COPY protected_state.py /opt/task-protected/protected_state.py
RUN /usr/bin/python3.10 /opt/task-build/install_inputs.py && rm -rf /opt/task-build
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 MUJOCO_GL=osmesa
WORKDIR /home/user
