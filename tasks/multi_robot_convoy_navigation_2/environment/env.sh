_fleet_had_nounset=0
case "$-" in *u*) _fleet_had_nounset=1; set +u ;; esac
source /opt/ros/humble/setup.bash
export PATH="/opt/fleet/bin:$PATH"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
if [ "$_fleet_had_nounset" = 1 ]; then set -u; fi
unset _fleet_had_nounset
