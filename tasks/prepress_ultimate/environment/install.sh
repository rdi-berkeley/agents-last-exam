#!/usr/bin/env bash
set -euo pipefail
cd /opt/install
echo '9c32cc94242f83914a83fb004aaf23b44625b3b94d82e0543f51ce7ebce10e3c  scribus-1.6.4.AppImage' | sha256sum -c -
chmod +x scribus-1.6.4.AppImage
./scribus-1.6.4.AppImage --appimage-extract >/dev/null
mv squashfs-root /opt/scribus
tar xzf gs_10.02.1_amd64_snap.tgz
unsquashfs -processors 2 -d /opt/ghostscript \
    gs_10.02.1_amd64_snap/gs_10.02.1_amd64.snap \
    usr/local lib/x86_64-linux-gnu/libidn.so.11 lib/x86_64-linux-gnu/libidn.so.11.6.16 usr/share/doc/libidn11
cp -a /opt/ghostscript/lib/x86_64-linux-gnu/libidn.so* /usr/local/lib/
ldconfig
ln -sf /opt/ghostscript/usr/local/bin/gs /usr/local/bin/gs
echo '1e35ec84f62c34d556b31fb54cfb52757e9dff7950b5d19a839cefbda5a125b6  /usr/local/bin/gs' | sha256sum -c -
test "$(gs --version)" = '10.02.1'
gs -q -dNODISPLAY -c quit
install -m 755 scribus /usr/local/bin/scribus
xvfb-run -a scribus --version
