#!/usr/bin/env bash
set -euo pipefail
install -d -o user -g user /home/user/output
cp -a /home/user/software/project /home/user/output/source
chmod -R u+w /home/user/output/source
chown -R user:user /home/user/output
