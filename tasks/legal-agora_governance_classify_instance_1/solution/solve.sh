#!/usr/bin/env bash
# The reference outcome: the corrected labels, each TRUE label with a verbatim supporting quote.
set -euo pipefail
cp "$(dirname "$0")/assets/agent_output.json" /media/user/data/agenthle/legal/agora_governance_classify_instance_1/base/output/agent_output.json
