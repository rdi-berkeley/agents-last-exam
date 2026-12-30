FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root

RUN apt-get update      && apt-get install -y --no-install-recommends         unzip libgl1-mesa-dri libgl1 libglu1-mesa libopengl0         libxkbcommon-x11-0 libxcb-cursor0 xdotool scrot mesa-utils      && rm -rf /var/lib/apt/lists/*

COPY assets/input.zip assets/software.zip /opt/mushroom-install/

RUN echo '830fddfcda6bb346de5cd7e3acd98c8ba4a18f59cd72c9fa9e3e6af62e194d64  /opt/mushroom-install/input.zip' | sha256sum -c -      && echo '6b0f3ea4e802cf93edac082d45655837eae5122e5158ef8e250659abc9ac5bab  /opt/mushroom-install/software.zip' | sha256sum -c -      && unzip -q /opt/mushroom-install/input.zip -d /home/user      && unzip -q /opt/mushroom-install/software.zip -d /home/user      && chmod +x /home/user/software/meshlab.sh /home/user/software/meshlab/usr/bin/meshlab      && chmod -R a+rX /home/user/input /home/user/software      && install -d -o user -g user /home/user/output /home/user/.config/VCG      && install -o user -g user -m 644 /home/user/software/meshlab/MeshLab_64bit_fp.conf /home/user/.config/VCG/MeshLab_64bit_fp.conf      && test "$(find /home/user/input/specimens -name mesh.obj -type f | wc -l)" -eq 186      && rm -rf /opt/mushroom-install

ENV LIBGL_ALWAYS_SOFTWARE=1      LP_NUM_THREADS=4      OMP_NUM_THREADS=4

RUN sed -i 's/cua-driver serve --socket/cua-driver serve --no-overlay --socket/' /usr/local/bin/start-cua-driver.sh      && grep -qF -- 'serve --no-overlay --socket' /usr/local/bin/start-cua-driver.sh
