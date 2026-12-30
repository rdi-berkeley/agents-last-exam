FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY install.sh /opt/trace-install.sh
RUN bash /opt/trace-install.sh && rm /opt/trace-install.sh
RUN sed -i -E 's/^RequiredComponents=.*/RequiredComponents=org.gnome.Shell;/'      /usr/share/gnome-session/sessions/ubuntu.session
RUN sed -i      's|^exec dbus-daemon --system --nofork$|chown messagebus:messagebus /run/dbus\nexec setpriv --reuid=messagebus --regid=messagebus --clear-groups dbus-daemon --system --nofork|'      /usr/local/bin/system-dbus.sh
COPY assets/input /opt/trace/input
RUN bash /opt/trace/input/runtime/build_native.sh      && chmod -R a+rX /opt/trace/input      && install -d -o user -g user /home/user/submission      && useradd --system --no-create-home --shell /usr/sbin/nologin trace-policy      && dpkg-query -W > /opt/trace/Dependency_Versions.tsv
RUN printf '%s\n' 'desktop-session-restored-r2-build60' > /opt/trace/image-generation
ENV TRACE_INPUT_DIR=/opt/trace/input
ENV ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ENV OPENBLAS_NUM_THREADS=1
ENV OMP_NUM_THREADS=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV LIBGL_ALWAYS_SOFTWARE=1
WORKDIR /home/user
