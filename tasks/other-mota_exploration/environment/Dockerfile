FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /opt/python/bin/python3 /usr/local/bin/python \
    && ln -s /opt/python/bin/pip3 /usr/local/bin/pip \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

# ---- standard Python packages: identical wherever a Task brings no runtime of its own ----
RUN python -m pip install --no-cache-dir \
        numpy==2.5.4 scipy==1.18.1 pandas==3.1.1 matplotlib==3.11.2 openpyxl==3.1.5 pyyaml==6.0.3
# ---- end of the standard Python packages ----

# Screenshots and input, the work of this Task: scrot and ImageMagick's import save the screen or
# a window to a PNG (xdotool and wmctrl are in the common tools); Pillow and PyAutoGUI, which v1.1
# runs used from Python (its VM had Pillow, NumPy and PyAutoGUI). PyAutoGUI goes in without its
# declared dependencies: on Linux it asks for python3-xlib 0.15, a second distribution of the
# Xlib package that would overwrite python-xlib 0.33, which it then uses; and PyGetWindow, which
# supports only Windows and macOS. python-xlib 0.33 and six 1.17.0 came with the base image's
# /opt/python up to 0.1.1 (the accepted runs had them); 0.1.3 no longer ships them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends scrot imagemagick \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir \
        pillow==13.0.0 pyscreeze==1.0.1 pytweening==1.2.0 pymsgbox==2.0.1 pyperclip==1.11.0 \
        python-xlib==0.33 six==1.17.0 \
    && python -m pip install --no-cache-dir --no-deps pyautogui==0.9.54 mouseinfo==0.1.3

# The packages' command-line tools (f2py, fonttools, ...) live in /opt/python/bin, which is not on
# the agent's PATH; link each one that /usr/local/bin does not already have.
RUN for f in /opt/python/bin/*; do n=$(basename "$f"); [ -e "/usr/local/bin/$n" ] || ln -s "$f" "/usr/local/bin/$n"; done \
    && chown -R root:root /usr/local

# Firefox ESR 153.7.0, the browser that runs the Flash player (v1.1's Windows VM had Edge and
# Chrome; Ubuntu 22.04 ships browsers only as snaps, which do not run in a container), as the
# other rebuilt desktop Tasks have it. Mozilla's release tarball, checked against its SHA256SUMS;
# a policy turns off updates, the first-run pages and the default-browser check, and it is the
# agent's handler for HTML files and links.
ARG FIREFOX=153.7.0esr
ARG FIREFOX_SHA256=7d2eb92ca3a7b2a83de092eb9b94c853980214de2fbfdccb2ac39d61c593c5a5
RUN apt-get update \
    && apt-get install -y --no-install-recommends libasound2 libdbus-glib-1-2 libx11-xcb1 libpci3 \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSLo /tmp/firefox.tar.xz \
        "https://ftp.mozilla.org/pub/firefox/releases/${FIREFOX}/linux-x86_64/en-US/firefox-${FIREFOX}.tar.xz" \
    && echo "${FIREFOX_SHA256}  /tmp/firefox.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/firefox.tar.xz -C /opt && rm /tmp/firefox.tar.xz \
    && ln -s /opt/firefox/firefox /usr/local/bin/firefox \
    && mkdir -p /opt/firefox/distribution \
    && printf '%s\n' '{"policies": {' \
        '  "DisableAppUpdate": true, "DontCheckDefaultBrowser": true, "DisableTelemetry": true,' \
        '  "DisableFirefoxStudies": true, "OverrideFirstRunPage": "", "OverridePostUpdatePage": "",' \
        '  "UserMessaging": {"SkipOnboarding": true, "WhatsNew": false, "ExtensionRecommendations": false,' \
        '                    "FeatureRecommendations": false, "MoreFromMozilla": false},' \
        '  "Preferences": {"datareporting.policy.dataSubmissionPolicyBypassNotification":' \
        '                  {"Value": true, "Status": "locked"}}' \
        '}}' > /opt/firefox/distribution/policies.json \
    && printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=Firefox' 'GenericName=Web Browser' \
        'Exec=/opt/firefox/firefox %u' 'Icon=/opt/firefox/browser/chrome/icons/default/default128.png' \
        'Terminal=false' 'Categories=Network;WebBrowser;' \
        'MimeType=text/html;application/xhtml+xml;x-scheme-handler/http;x-scheme-handler/https;' \
        > /usr/share/applications/firefox.desktop \
    && chown -R root:root /opt/firefox \
    && /opt/firefox/firefox --version
# Newer BuildKit makes the parent directories a COPY --chmod creates without the x bit, so each
# destination directory is made first.
RUN install -d -m 0755 -o root -g root /opt/firefox/defaults/pref
COPY --chmod=0644 firefox/ale-offline.js /opt/firefox/defaults/pref/ale-offline.js

# The game's intro waits on its own sound: in Firefox without a sound server it stalls on the
# studio logo, as v1.1's desktop Ruffle did without an audio device. The desktop's PulseAudio
# (a null sink) is found through XDG_RUNTIME_DIR; naming its socket for every client lets a
# browser started without that variable find it too.
RUN printf '%s\n' 'default-server = unix:/tmp/runtime-user/pulse/native' \
        > /etc/pulse/client.conf.d/50-desktop-session.conf

# The Flash player: Ruffle 0.2.0's self-hosted web build, the release v1.1's machine had as a
# desktop program (whose Linux build needs glibc 2.39; this base has 2.35, and in v1.1 the desktop
# build stalled on the intro without a sound device). GitHub's release asset, checked against its
# published SHA-256. The page (player/index.html) loads input/mota-24.swf,
# with Ruffle's autoplay on, its unmute overlay hidden and its WebGL renderer; serve_player.py
# serves it on 127.0.0.1:8095, started by setup. The player is read-only to the agent.
ARG RUFFLE_URL=https://github.com/ruffle-rs/ruffle/releases/download/v0.2.0/ruffle-0.2.0-web-selfhosted.zip
ARG RUFFLE_SHA256=4b64aad3e188a02fc8775fdbe9da73d1d9e6c71c476ce20ce26ee0343f08d153
ARG BASE=/media/user/data/agenthle/other/mota_exploration/mota_24_ez
RUN install -d -m 0755 -o root -g root /opt/mota-player
COPY --chmod=0644 player/index.html player/serve_player.py /opt/mota-player/
RUN curl -fsSLo /tmp/ruffle.zip "$RUFFLE_URL" \
    && echo "${RUFFLE_SHA256}  /tmp/ruffle.zip" | sha256sum -c - \
    && unzip -q /tmp/ruffle.zip -d /opt/mota-player/ruffle && rm /tmp/ruffle.zip \
    && grep -q '"version":"0.2.0"' /opt/mota-player/ruffle/package.json \
    && chown -R root:root /opt/mota-player \
    && chmod -R u+rwX,go+rX,go-w /opt/mota-player \
    && useradd --system --no-create-home --user-group --shell /usr/sbin/nologin mota-player \
    && install -d -m 0755 -o mota-player -g mota-player /var/lib/mota-player \
    && printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=Magic Tower (Ruffle)' \
        'Comment=Play input/mota-24.swf in Ruffle 0.2.0' "Exec=${BASE}/software/play_mota.sh" \
        'Icon=applications-games' 'Terminal=false' 'Categories=Game;' \
        > /usr/share/applications/magic-tower.desktop

# Firefox is the agent's handler for HTML and links. The game's entry is also an icon on the
# desktop; GNOME's desktop launches a .desktop file only once it is marked trusted (its "Allow
# Launching"), a mark kept in the session's metadata store, so the session sets it at login.
RUN install -d -o user -g user /home/user/.config \
    && printf '%s\n' '[Default Applications]' 'text/html=firefox.desktop' \
        'application/xhtml+xml=firefox.desktop' 'x-scheme-handler/http=firefox.desktop' \
        'x-scheme-handler/https=firefox.desktop' > /home/user/.config/mimeapps.list \
    && chown user:user /home/user/.config/mimeapps.list \
    && install -o user -g user -m 0755 /usr/share/applications/magic-tower.desktop \
        /home/user/Desktop/magic-tower.desktop \
    && printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=Trust the Magic Tower desktop icon' \
        'Exec=gio set /home/user/Desktop/magic-tower.desktop metadata::trusted true' \
        'Terminal=false' 'NoDisplay=true' 'X-GNOME-Autostart-enabled=true' \
        > /etc/xdg/autostart/mota-desktop-icon.desktop

# os.cpu_count() reports the Host's CPUs in a container, so the thread pools NumPy's BLAS and
# OpenMP start are held to the 8 CPUs of v1.1's g2-standard-8.
ENV OMP_NUM_THREADS=8 MKL_NUM_THREADS=8 OPENBLAS_NUM_THREADS=8

# The v1.1 task directory: input/ holds only the game, byte for byte from the
# v1.1 data release (its unrelated RPG Maker template, mota_template/, is left out), and software/
# the launcher; v1.1's Ruffle.lnk and its encrypted reference archive are not staged. Directories
# allow scratch files without allowing replacement of the supplied game or launcher.
COPY --chown=root:root assets/mota_24_ez/input/ /opt/mota-player/input/
RUN install -d -m 1775 -o root -g user ${BASE} ${BASE}/input ${BASE}/software \
    && ln /opt/mota-player/input/mota-24.swf ${BASE}/input/mota-24.swf
COPY --chown=root:root --chmod=0755 player/play_mota.sh ${BASE}/software/play_mota.sh
RUN install -d -o user -g user ${BASE}/output \
    && chmod 0755 /opt/mota-player/input \
    && chmod 0644 /opt/mota-player/input/mota-24.swf ${BASE}/input/mota-24.swf \
    && find ${BASE} -exec touch -h -d @1779472440 {} +

# Smoke test, as the agent: the game is the v1.1 file, the inputs share one time, the screenshot
# tools and Python packages are there, and the page's server answers on 127.0.0.1 with the page,
# Ruffle's script and WebAssembly and the game itself. The full route (Firefox, Ruffle, the game
# to floor 5) is the calibration case `solution`.
USER user
RUN echo "40926f44642f8b810caec67a80ac371080f34b7064fdf86a5dc1b4bd66101896  ${BASE}/input/mota-24.swf" \
        | sha256sum -c - \
    && test "$(find ${BASE} -printf '%T@\n' | sort -u)" = "1779472440.0000000000" \
    && test "$(stat -c %a ${BASE}/input/mota-24.swf)" = 644 \
    && test ! -w ${BASE}/input/mota-24.swf && test -k ${BASE}/input \
    && test ! -w /opt/mota-player/input && test ! -w /var/lib/mota-player \
    && test "$(stat -c %a ${BASE}/software/play_mota.sh)" = 755 \
    && for c in scrot import xdotool wmctrl firefox curl; do command -v $c > /dev/null || exit 1; done \
    && HOME=/tmp/smoke-home python -c "import PIL.Image, PIL.ImageGrab, numpy, pyscreeze, pytweening, pymsgbox; \
assert PIL.__version__ == '13.0.0'" \
    && (python /opt/mota-player/serve_player.py /tmp/smoke-receipt > /tmp/player.log 2>&1 & echo $! > /tmp/player.pid) \
    && for i in $(seq 30); do curl -fsS --max-time 2 http://127.0.0.1:8095/index.html > /tmp/index.html && break || sleep 1; done \
    && grep -q 'input/mota-24.swf' /tmp/index.html \
    && curl -fsS --max-time 10 -o /tmp/ruffle.js http://127.0.0.1:8095/ruffle/ruffle.js \
    && cmp -s /tmp/ruffle.js /opt/mota-player/ruffle/ruffle.js \
    && for w in /opt/mota-player/ruffle/*.wasm; do \
         curl -fsS --max-time 30 -o /tmp/r.wasm -w '%{content_type}\n' "http://127.0.0.1:8095/ruffle/$(basename $w)" \
           | grep -qx 'application/wasm' && cmp -s /tmp/r.wasm "$w" || exit 1; done \
    && curl -fsS --max-time 30 -o /tmp/game.swf http://127.0.0.1:8095/input/mota-24.swf \
    && cmp -s /tmp/game.swf ${BASE}/input/mota-24.swf \
    && for attempt in $(seq 10); do test -s /tmp/smoke-receipt && break || sleep 1; done \
    && test "$(cat /tmp/smoke-receipt)" = "$(sha256sum /tmp/game.swf | cut -d' ' -f1)" \
    && rm /tmp/smoke-receipt \
    && kill "$(cat /tmp/player.pid)" \
    && rm -rf /tmp/index.html /tmp/ruffle.js /tmp/r.wasm /tmp/game.swf /tmp/player.pid /tmp/player.log /tmp/smoke-home
USER root
RUN test -z "$(find /home/user ! -user user)"
