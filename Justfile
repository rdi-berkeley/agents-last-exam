# Task authoring surface.
#
# Run these recipes with a sibling Orbit engine checkout.
ENGINE := "../orbit"

_default:
    @just --list

# Structural checks for every Task, without starting a container.
lint:
    @uv run --project {{ ENGINE }} orbit lint .

# Score every calibration case of one Task against its expectation.
calibrate path:
    @uv run --project {{ ENGINE }} orbit calibrate tasks/{{ path }}

# Run one Task with an agent.
run path *args:
    @uv run --project {{ ENGINE }} orbit run tasks/{{ path }} {{ args }}
