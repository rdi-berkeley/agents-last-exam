FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
ENV DEBIAN_FRONTEND=noninteractive
COPY install.sh /opt/cwb/install.sh
RUN bash /opt/cwb/install.sh base
RUN sed -i '1s|#!/usr/bin/python3$|#!/usr/bin/python3.10|' /usr/bin/supervisord /usr/bin/supervisorctl &&      sed -i 's/python3\.10/python3.12/g' /usr/local/bin/start-gnome.sh &&      /usr/bin/supervisord --version &&      /usr/bin/python3.12 -c 'import dbus, dbusmock'
RUN apt-get install -y --no-install-recommends ubuntu-session gnome-session-bin pulseaudio pulseaudio-utils &&      sed -i '/<user>messagebus<\/user>/d' /usr/share/dbus-1/system.conf &&      test -x /usr/bin/gnome-session && test -x /usr/bin/pulseaudio
RUN sed -i -E 's/^RequiredComponents=.*/RequiredComponents=org.gnome.Shell;/' /usr/share/gnome-session/sessions/ubuntu.session &&      mkdir -p /tmp/.ICE-unix && chmod 1777 /tmp/.ICE-unix
COPY assets/openfoam12_20250206_amd64.deb /opt/cwb/openfoam12_20250206_amd64.deb
RUN bash /opt/cwb/install.sh engine
COPY assets/input /home/user/input
ENV PATH=/opt/cwb/bin:${PATH}      WM_PROJECT_SITE=/opt/cwb      FOAM_BASHRC=/opt/openfoam12/etc/bashrc      PYTHONPATH=/home/user/input/src      CWB_OUTPUT=/home/user/output      CWB_LIBDIR=/opt/cwb/lib      OMP_NUM_THREADS=1      OPENBLAS_NUM_THREADS=1      MPLCONFIGDIR=/home/user/work/.matplotlib
COPY wmake-wrapper.py /opt/cwb/bin/wmake
RUN chmod 755 /opt/cwb/bin/wmake && cp /opt/cwb/bin/wmake /opt/cwb/bin/wmakeLnInclude
RUN mkdir -p /opt/cwb/lib /opt/cwb/bin /home/user/output /home/user/work &&      ln -s /usr/bin/python3 /opt/cwb/bin/python3 &&      useradd --system --no-create-home --shell /usr/sbin/nologin cwb-controller &&      bash -c 'source /opt/openfoam12/etc/bashrc; cd /home/user/input/src/foam/cwbControl; wmake libso' &&      test -z "$(find /home/user/input -type l -print -quit)" &&      cp -a /home/user/input/assets/minimal_case /opt/cwb/smoke &&      bash -c 'source /opt/openfoam12/etc/bashrc; cd /opt/cwb/smoke; foamDictionary system/controlDict -entry endTime -set 0.01; blockMesh > log.blockMesh; checkMesh > log.checkMesh; icoFoam > log.icoFoam' &&      rm -rf /opt/cwb/smoke /home/user/input/src/foam/cwbControl/Make/linux64GccDPInt32Opt &&      chown -R user:user /opt/cwb/lib /home/user/input /home/user/output /home/user/work &&      /usr/bin/python3.12 -c 'import sys,numpy,scipy,yaml; assert sys.version_info[:2] == (3,12)'
COPY check-python.sh /opt/cwb/check-python.sh
RUN bash /opt/cwb/check-python.sh
COPY check-wmake.py /opt/cwb/check-wmake.py
RUN runuser -u user -- /usr/bin/python3.12 /opt/cwb/check-wmake.py > /opt/cwb/wmake-self-check.json &&      cat /opt/cwb/wmake-self-check.json && test -z "$(find /home/user/input -type l -print -quit)"
WORKDIR /home/user/input
