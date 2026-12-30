#!/usr/bin/env bash
set -euo pipefail
mkdir -p /home/user/output/project /home/user/output/evidence
cp assets/reference/Assembly_Reference.epro2 /home/user/output/project/
cp assets/review.md /home/user/output/review.md
for name in Reference_population.json Reference_calculations.html Assembly_verification.html Design_evidence.json Native_audit.json Electrical_results.json Field_results.json Loop_results.json CAN_results.json Assembly_results.json Population_fit.json Service_fixture.json inspect_design.py check_reference.py electrical_budget.py field_model.py loop_model.py can_network.py assembly_budget.py check_population_fit.py; do
  cp "assets/reference/$name" /home/user/output/evidence/
done
timeout 150s lceda-pro open --path /home/user/output/project/Assembly_Reference.epro2
