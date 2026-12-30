# Odoo 19 Community, the build the v1.1 audit replayed the workflow on: the odoo package of
# Docker Hub's official odoo:19.0-20260528 image (Debian package odoo 19.0.20260528) and its
# wkhtmltopdf 0.12.6.1 (patched Qt).
FROM docker.io/library/odoo:19.0-20260528@sha256:b81c76750665681327f0193afcc8a54ed0348e8cac3bdaef1b7f4abea5471eed AS odoo-release

FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
# One Python for the agent: python, python3 and pip are the base's /opt/python 3.12.
# /usr/local goes back to root: the base leaves it to the agent account, and root's PATH
# finds python3 there (AgentsLastExam/ale#135).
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

# PostgreSQL 16.16 from the PostgreSQL project's apt repository (Ubuntu 22.04 has only 14), the
# release the v1.1 audit ran the workflow on, with its clients (psql, pg_dump, pg_restore,
# createdb, ...). The cluster 16/main is made here with UTF-8 and C.UTF-8, and its
# authentication is pg_hba.conf: the postgres superuser only by peer, every other role by password.
ARG PG_VERSION=16.16-1.pgdg22.04+1
ARG PGDG_KEY_SHA256=0144068502a1eddd2a0280ede10ef607d1ec592ce819940991203941564e8e76
RUN install -d /usr/share/postgresql-common/pgdg /etc/postgresql-common \
    && curl -fsSLo /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "${PGDG_KEY_SHA256}  /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc" | sha256sum -c - \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt jammy-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql-16=${PG_VERSION} postgresql-client-16=${PG_VERSION} libpq-dev \
    && rm -rf /var/lib/apt/lists/* \
    && pg_createcluster --locale=C.UTF-8 --encoding=UTF8 16 main
COPY --chown=postgres:postgres --chmod=0640 odoo/pg_hba.conf /etc/postgresql/16/main/pg_hba.conf

# Odoo's Python libraries in the one Python, at the versions of the official image (Ubuntu
# 24.04's packages of them), except those the base and the standard layer already have (Pillow
# 11.3.0, python-dateutil, six, openpyxl, PyYAML). psycopg2 and rjsmin build here from source
# with the base's gcc, as Debian builds them (CFLAGS set, or rjsmin compiles in coverage
# counters); pycairo and rlPyCairo, reportlab's bitmap renderer (barcodes in reports), build
# against cairo's headers, which are removed again; geoip2 goes in without aiohttp, which only
# its web-service client needs (Odoo's web client fails without geoip2); libmagic is
# python-magic's library. The odoo package itself is on the path through odoo.pth, and the odoo
# command (also odoo-bin) runs it. Then the report fonts and wkhtmltopdf's X fonts, and ss and
# netstat, with which six v1.1 configurations checked that Odoo listened.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmagic1 libcairo2-dev pkg-config \
    && CC=gcc LDSHARED="gcc -shared" CFLAGS="-O2" python -m pip install --no-cache-dir \
        asn1crypto==1.5.1 attrs==23.2.0 Babel==2.10.3 beautifulsoup4==4.12.3 cbor2==5.6.2 \
        certifi==2023.11.17 chardet==5.2.0 charset-normalizer==3.3.2 cryptography==41.0.7 \
        docopt==0.6.2 docutils==0.20.1 freezegun==1.2.1 gevent==24.2.1 greenlet==3.0.3 idna==3.6 \
        isodate==0.6.1 Jinja2==3.1.2 libsass==0.22.0 lxml==5.2.1 lxml-html-clean==0.1.1 \
        MarkupSafe==2.1.5 num2words==0.5.13 ofxparse==0.21 passlib==1.7.4 \
        pdfminer.six==20221105 phonenumbers==8.12.57 platformdirs==4.2.0 polib==1.1.1 \
        psutil==5.9.8 psycopg2==2.9.9 pyOpenSSL==23.2.0 PyPDF2==2.12.1 pypng==0.20220715.0 \
        pyserial==3.5 python-magic==0.4.27 python-slugify==8.0.4 python-stdnum==1.19 pytz==2024.1 \
        pyusb==1.2.1 qrcode==7.4.2 reportlab==4.1.0 requests==2.31.0 requests-file==1.5.1 \
        requests-toolbelt==1.0.0 rjsmin==1.2.0 roman==3.3 soupsieve==2.5 typing_extensions==4.10.0 \
        Unidecode==1.3.8 urllib3==2.0.7 vobject==0.9.6.1 watchdog==3.0.0 Werkzeug==3.0.1 \
        xlrd==2.0.1 XlsxWriter==3.1.9 xlwt==1.3.0 zeep==4.2.1 zope.event==5.0 zope.interface==6.1 \
        pycairo==1.25.1 rlPyCairo==0.3.0 freetype-py==2.4.0 maxminddb==2.5.2 \
    && python -m pip install --no-cache-dir --no-deps geoip2==2.9.0 \
    && python -m pip check \
    && apt-get purge -y --auto-remove libcairo2-dev pkg-config \
    && rm -rf /var/lib/apt/lists/* \
    && chown -R root:root /opt/python
COPY --from=odoo-release /usr/lib/python3/dist-packages/odoo /opt/odoo/odoo
COPY --from=odoo-release /usr/lib/python3/dist-packages/odoo-19.0.post20260528.egg-info /opt/odoo/odoo-19.0.post20260528.egg-info
COPY --from=odoo-release /usr/local/bin/wkhtmltopdf /usr/local/bin/wkhtmltoimage /usr/local/bin/
RUN chown -R root:root /opt/odoo /usr/local/bin/wkhtmltopdf /usr/local/bin/wkhtmltoimage \
    && echo /opt/odoo > /opt/python/lib/python3.12/site-packages/odoo.pth \
    && printf '%s\n' '#!/opt/python/bin/python3' 'import odoo.cli' '' 'if __name__ == "__main__":' \
        '    odoo.cli.main()' > /usr/local/bin/odoo \
    && chmod 0755 /usr/local/bin/odoo && ln -s odoo /usr/local/bin/odoo-bin \
    && apt-get update \
    && apt-get install -y --no-install-recommends xfonts-75dpi xfonts-base fontconfig libjpeg-turbo8 \
        fonts-dejavu-core fonts-inconsolata fonts-font-awesome fonts-roboto-unhinted gsfonts \
        iproute2 net-tools \
    && rm -rf /var/lib/apt/lists/* \
    && wkhtmltopdf --version && odoo --version

# Firefox ESR 153.7.0, the browser for Odoo's web interface (v1.1's machine had Edge and
# Chrome; Ubuntu 22.04 ships browsers only as snaps, which do not run in a container). Mozilla's
# release tarball, checked against its SHA256SUMS; a policy turns off updates, the first-run
# pages, the default-browser check and the offer to save the Odoo login, and it is the
# agent's handler for links.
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
        '  "OfferToSaveLogins": false,' \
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
RUN install -d -o user -g user /home/user/.config \
    && printf '%s\n' '[Default Applications]' 'text/html=firefox.desktop' \
        'application/xhtml+xml=firefox.desktop' 'x-scheme-handler/http=firefox.desktop' \
        'x-scheme-handler/https=firefox.desktop' > /home/user/.config/mimeapps.list \
    && chown user:user /home/user/.config/mimeapps.list

ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
# The odoo command reads the service's configuration by default, as in the official image.
ENV ODOO_RC=/etc/odoo/odoo.conf

# The services: PostgreSQL as postgres and Odoo as odoo (/etc/odoo/odoo.conf: database role odoo,
# not a superuser, owner of odoo_compact), both started by supervisord with the machine. The
# start database is built here through Odoo (odoo/build_db.sh): no demo data, the apps the
# workflow needs, one company, warehouses WH and My Co. pgverify is the account the verifier
# runs its own PostgreSQL instance as (tests/verify.py); the agent's account can be neither.
COPY --chmod=0755 odoo/start-postgresql.sh odoo/start-odoo.sh /opt/odoo-task/
COPY --chmod=0644 odoo/supervisor-postgresql.conf /etc/supervisor/conf.d/40-postgresql.conf
COPY --chmod=0644 odoo/supervisor-odoo.conf /etc/supervisor/conf.d/45-odoo.conf
# /etc/odoo exists before the COPY: newer BuildKit gives the parent a COPY --chmod creates the
# file mode (0644, not traversable), older BuildKit 0755.
RUN install -d -m 0755 /etc/odoo
COPY --chmod=0644 odoo/odoo.conf /etc/odoo/odoo.conf
COPY odoo/build_db.sh odoo/attachments_in_db.py odoo/start_state.py /tmp/odoo-init/
RUN useradd --system --home-dir /var/lib/odoo --shell /usr/sbin/nologin odoo \
    && install -d -o odoo -g odoo -m 0750 /var/lib/odoo \
    && install -d -o odoo -g odoo -m 0755 /var/log/odoo \
    && useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin pgverify \
    && install -d -o root -g pgverify -m 0750 /var/lib/pgverify \
    && bash /tmp/odoo-init/build_db.sh \
    && rm -rf /tmp/odoo-init /var/log/postgresql/postgresql-16-main.log

# The v1.1 task directory: input/prompt.txt from the v1.1 data release and an empty output/,
# owned by the agent. v1.1's software/ (launch_odoo.cmd and a shortcut, which only opened the
# URL in a browser) is left out.
ARG BASE=/media/user/data/agenthle/business_finance/odoo/odoo_compact
COPY --chown=user:user assets/odoo_compact/input/ ${BASE}/input/
RUN echo "fff6738609daceb731dc55f6cd9f74b623c73887dbad8409800060808d92d24b  ${BASE}/input/prompt.txt" | sha256sum -c - \
    && install -d -o user -g user ${BASE}/output \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/business_finance \
        /media/user/data/agenthle/business_finance/odoo

# Smoke test: PostgreSQL and Odoo start as their services do, then, as the agent with a scratch
# HOME, psql signs in as odoo but not as postgres, Odoo answers XML-RPC with the start state,
# odoo shell runs on /etc/odoo/odoo.conf, the one Python imports odoo beside the standard layer,
# and Firefox renders the login page; the build fails otherwise. The desktop route is checked by
# the env-gui-check calibration case.
COPY --chmod=0755 smoke.sh smoke_services.sh /tmp/smoke/
RUN bash /tmp/smoke/smoke_services.sh && rm -rf /tmp/smoke \
    && test -z "$(find /home/user ! -user user)"
