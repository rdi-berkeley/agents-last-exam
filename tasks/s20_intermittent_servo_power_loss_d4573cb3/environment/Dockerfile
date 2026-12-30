FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
# kicad-nightly 202609150250+2291d3f224 and the packages it needs from the same KiCad PPA. The PPA keeps only its newest build.
COPY assets/kicad-nightly/ /tmp/kicad-nightly/
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends software-properties-common gpg-agent xvfb fonts-dejavu-core /tmp/kicad-nightly/*.deb && rm -rf /var/lib/apt/lists/* /tmp/kicad-nightly
RUN python3 -m pip install --no-cache-dir pillow==11.3.0 shapely==2.1.2 sexpdata==1.0.2
COPY cad-tools /opt/cad-tools
RUN install -d -o user -g user /home/user/input/original /home/user/output
COPY assets/Servo_Controller.epro2 assets/START_HERE.txt /home/user/input/original/
COPY ["assets/CONVERSION.md", "/home/user/input/CONVERSION.md"]
RUN install -d -o user -g user /home/user/.config/kicad && chown -R user:user /home/user/input /home/user/.config/kicad && runuser -u user -- python3 /opt/cad-tools/convert.py /home/user/input/original/Servo_Controller.epro2 /home/user/input/Servo_Controller
RUN chown -R user:user /home/user/input /home/user/output
