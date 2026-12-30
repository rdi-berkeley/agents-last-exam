FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends      build-essential ca-certificates curl git xz-utils zstd libgmp-dev      libssl-dev zlib1g-dev libffi-dev libbz2-dev libreadline-dev libsqlite3-dev      liblzma-dev libncursesw5-dev uuid-dev && rm -rf /var/lib/apt/lists/*
COPY install.sh /opt/task-install.sh
RUN bash /opt/task-install.sh && rm /opt/task-install.sh
ENV PATH="/opt/python/bin:/opt/lean/bin:${PATH}"
ENV LEAN_PATH="/opt/circuit-spec:/opt/mathlib/.lake/build/lib/lean:/opt/mathlib/.lake/packages/batteries/.lake/build/lib/lean:/opt/mathlib/.lake/packages/Qq/.lake/build/lib/lean:/opt/mathlib/.lake/packages/aesop/.lake/build/lib/lean:/opt/mathlib/.lake/packages/proofwidgets/.lake/build/lib/lean:/opt/mathlib/.lake/packages/importGraph/.lake/build/lib/lean:/opt/mathlib/.lake/packages/LeanSearchClient/.lake/build/lib/lean:/opt/mathlib/.lake/packages/plausible/.lake/build/lib/lean:/opt/mathlib/.lake/packages/Cli/.lake/build/lib/lean"
COPY assets/ /home/user/input/
RUN mkdir -p /opt/circuit-spec /home/user/output &&      cp /home/user/input/CircuitSpec.lean /opt/circuit-spec/CircuitSpec.lean &&      LEAN_PATH="$(cat /opt/mathlib-path)" lean -R /opt/circuit-spec -o /opt/circuit-spec/CircuitSpec.olean /opt/circuit-spec/CircuitSpec.lean &&      printf 'export PATH="/opt/python/bin:/opt/lean/bin:$PATH"\nexport LEAN_PATH="/opt/circuit-spec:%s"\n' "$(cat /opt/mathlib-path)" > /etc/profile.d/circuit-env.sh &&      ln -sf /opt/lean/bin/lean /usr/local/bin/lean &&      ln -sf /opt/lean/bin/lake /usr/local/bin/lake &&      chown -R user:user /home/user/output &&      chmod -R a+rX /opt/lean /opt/mathlib /opt/circuit-spec /home/user/input
RUN printf '\nsource /etc/profile.d/circuit-env.sh\n' >> /home/user/.bashrc
WORKDIR /home/user
