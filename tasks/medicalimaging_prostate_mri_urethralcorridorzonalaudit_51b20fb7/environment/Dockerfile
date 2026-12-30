FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN apt-get update && apt-get install -y --no-install-recommends      libxcb-cursor0 libxcb-xinerama0 libxcb-icccm4 libxcb-image0      libxcb-keysyms1 libxcb-render-util0 libxkbcommon-x11-0 libopengl0      libglu1-mesa xdotool && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir numpy==1.26.4 scipy==1.17.1      nibabel==5.4.2 pynrrd==1.1.3 SimpleITK==2.5.3 matplotlib==3.10.8
COPY assets/itksnap-linux.tar.gz /opt/itksnap-linux.tar.gz
RUN echo '10524c143d329c197a6ce05ac112dcd5686f9c0d4b3b985c2287c02de923948c  /opt/itksnap-linux.tar.gz' | sha256sum -c -      && mkdir -p /opt/itksnap && tar -xzf /opt/itksnap-linux.tar.gz      -C /opt/itksnap --strip-components=1 && rm /opt/itksnap-linux.tar.gz      && ln -s /opt/itksnap/bin/itksnap-wt /usr/local/bin/itksnap-wt      && ln -s /opt/itksnap/bin/c3d /usr/local/bin/c3d
COPY itksnap-launch /usr/local/bin/itksnap
RUN chmod 755 /usr/local/bin/itksnap
COPY assets/input/ /home/user/input/
COPY ["assets/DATA_NOTES.txt", "/home/user/input/DATA_NOTES.txt"]
COPY initialize.py /opt/task-initialize.py
RUN python3 /opt/task-initialize.py && rm /opt/task-initialize.py      && chown -R user:user /home/user/input /home/user/work /home/user/output /home/user/Desktop
