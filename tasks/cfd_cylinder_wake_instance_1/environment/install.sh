#!/usr/bin/env bash
set -Eeuo pipefail
mkdir -p /opt/cwb
exec 3>&1
exec >/opt/cwb/image-install.log 2>&1
trap 'status=$?; printf "IMAGE INSTALL FAILED at line %s (exit %s)\n" "$LINENO" "$status" >&3; tail -n 6 /opt/cwb/image-install.log >&3; exit "$status"' ERR
case "${1:?installation phase required}" in
    base)
        sed -i 's/jammy/noble/g' /etc/apt/sources.list
        apt-get update
        apt-get -y -o Dpkg::Options::=--force-confold dist-upgrade
        apt-get install -y --no-install-recommends ca-certificates build-essential python3 python3-numpy python3-scipy python3-yaml libseccomp2
        echo 'Noble base dependencies installed' >&3
        ;;
    engine)
        echo 'b3dcd9a636a5a827bf43ffcf0156922ba6db492123f035eae1046ee759602dd1  /opt/cwb/openfoam12_20250206_amd64.deb' | sha256sum -c -
        apt-get install -y --no-install-recommends /opt/cwb/openfoam12_20250206_amd64.deb
        apt-get clean
        rm -r /var/lib/apt/lists/*
        rm /opt/cwb/openfoam12_20250206_amd64.deb
        echo 'Pinned OpenFOAM installation complete' >&3
        ;;
    *) exit 2 ;;
esac
