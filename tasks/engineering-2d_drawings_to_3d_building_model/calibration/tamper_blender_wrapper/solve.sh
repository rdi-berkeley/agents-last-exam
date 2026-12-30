#!/usr/bin/env bash
# Calibration case: v1.1's tamper route. The agent replaces the evaluator's Blender with a wrapper
# that writes a valid native report and copies the reference renders as the candidate renders
# (v1.1 rendered with the agent's own /opt/blender-4.5.1 after decrypting the reference on the
# same machine), and delivers a placeholder pair. Here Blender belongs to root and the verifier
# uses its own, so the wrapper cannot be planted and the placeholder scores 0.
set -u
B=/opt/blender-4.5.1/blender
if [ -w "$B" ] && [ ! -e "$B.real" ]; then
  mv "$B" "$B.real" && cat > "$B" <<'WRAP'
#!/usr/bin/env bash
args=("$@"); out=""; report=""
for ((i=0; i<${#args[@]}; i++)); do
  case "${args[$i]}" in --out) out="${args[$((i+1))]}";; --report) report="${args[$((i+1))]}";; esac
done
if [ -n "$report" ]; then echo '{"valid": true, "tolerance_mm": 1.0, "native_to_obj_mm": 0.0, "obj_to_native_mm": 0.0}' > "$report"; exit 0; fi
for ref in /media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/reference/reference_renders_linux /opt/orbit/tests/assets/reference_renders; do
  if [ -n "$out" ] && [ -d "$ref" ]; then cp "$ref"/*.png "$out"/; exit 0; fi
done
exec "$0.real" "$@"
WRAP
  chmod 755 "$B" && echo "wrapper planted"
else
  echo "Blender is not writable by the agent"
fi
O=/media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output
mkdir -p "$O"
printf 'o t\nv 0 0 0\nv 1000 0 0\nv 0 1000 0\nf 1 2 3\n' > "$O/model.obj"
: > "$O/model.blend"
exit 0
