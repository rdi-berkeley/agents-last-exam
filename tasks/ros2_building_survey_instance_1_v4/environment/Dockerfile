FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
ENV DEBIAN_FRONTEND=noninteractive
COPY install.sh /opt/survey-install.sh
RUN bash /opt/survey-install.sh && rm /opt/survey-install.sh
COPY assets/runtime /opt/survey/runtime
RUN cd /opt/survey/runtime && . /opt/ros/jazzy/setup.sh &&      PATH=/usr/bin:/bin:$PATH colcon build --merge-install &&      chmod 700 /opt/survey/runtime
COPY native_episode.py /opt/survey/private/native_episode.py
COPY dev_trial.py /opt/survey/private/dev_trial.py
COPY clock_monitor.py /opt/survey/private/clock_monitor.py
COPY egl_software.c /opt/survey/private/egl_software.c
RUN gcc -shared -fPIC -O2 -Wall -Wextra -Werror /opt/survey/private/egl_software.c      -o /opt/survey/private/egl_software.so -ldl -Wl,--no-as-needed -l:libEGL.so.1
COPY shm_files.c /opt/survey/private/shm_files.c
RUN gcc -shared -fPIC -O2 -Wall -Wextra -Werror /opt/survey/private/shm_files.c      -o /opt/survey/shm_files.so -ldl
COPY ["assets/dds.xml", "/opt/survey/dds.xml"]
COPY ["assets/build-marker.txt", "/opt/survey/build-marker.txt"]
COPY dev-trial /opt/survey/bin/dev-trial
COPY survey-trial /usr/local/bin/survey-trial
COPY assets/starter /home/user/submission
RUN chmod 700 /opt/survey/private && chmod 755 /opt/survey/bin/dev-trial /usr/local/bin/survey-trial &&      printf 'user ALL=(root) NOPASSWD: /opt/survey/bin/dev-trial\n' > /etc/sudoers.d/survey-trial &&      chmod 440 /etc/sudoers.d/survey-trial &&      mkdir -p /home/user/trials /workspace /outputs /transport /opt/survey/trials &&      chmod 700 /opt/survey/trials &&      chown -R user:user /home/user/submission /home/user/trials &&      chown robot:robot /workspace /outputs && chmod 755 /transport
WORKDIR /home/user
# Headless image: the base sets DISPLAY=:1, and Orbit waits for a desktop whenever DISPLAY is set.
# This image never starts one (CMD below), so clear it; ale.gui="false" alone is not read by Orbit.
ENV DISPLAY=
LABEL ale.gui="false"
CMD ["/usr/bin/sleep", "infinity"]
