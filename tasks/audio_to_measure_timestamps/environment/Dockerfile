FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

COPY install.sh /tmp/audio-measures-install.sh
RUN bash /tmp/audio-measures-install.sh && rm /tmp/audio-measures-install.sh
COPY assets/recording.wav /home/user/input/recording.wav
COPY build-id /opt/audio-to-measure-build-id
RUN mkdir -p /home/user/output      && chown -R user:user /home/user/input /home/user/output
