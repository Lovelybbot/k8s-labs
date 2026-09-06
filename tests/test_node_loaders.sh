#!/usr/bin/env bash
# Exercise curl|bash without network, sudo, Python installation or VM changes.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
scratch="$(mktemp -d)"
trap 'rm -f -- "$scratch/bin/curl" "$scratch/bin/python3" "$scratch/started" "$scratch/output"; rmdir -- "$scratch/bin" "$scratch"' EXIT
mkdir "$scratch/bin"
export MODULE_SOURCE="$root/infra/nodes/node_setup.py"
export STARTED_FILE="$scratch/started"
cat > "$scratch/bin/curl" <<'CURL'
#!/usr/bin/env bash
set -euo pipefail
case "${TEST_DOWNLOAD_MODE:-ok}" in
  fail) exit 22 ;;
  corrupt) printf '%s\n' 'corrupted module' > "${@: -1}" ;;
  ok) cp -- "$MODULE_SOURCE" "${@: -1}" ;;
esac
CURL
cat > "$scratch/bin/python3" <<'PYTHON'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "${@:2}" > "$STARTED_FILE"
PYTHON
chmod +x "$scratch/bin/curl" "$scratch/bin/python3"
export PATH="$scratch/bin:$PATH"

for role in master worker; do
  for mode in ok fail corrupt; do
    export TEST_DOWNLOAD_MODE="$mode"
    rm -f -- "$STARTED_FILE"
    # stdin execution forces the remote bootstrap path; curl above is a stub.
    if bash -s -- --node-ip 192.168.0.201 --dry-run < "$root/infra/nodes/$role.sh" > "$scratch/output" 2>&1; then
      [[ "$mode" == ok ]] || { cat "$scratch/output"; echo "Unexpected success: $role/$mode"; exit 1; }
      [[ -f "$STARTED_FILE" ]] || { echo 'Python was not started'; exit 1; }
      [[ "$(head -n 1 "$STARTED_FILE")" == "$role" ]] || { echo 'Wrong role'; exit 1; }
    else
      [[ "$mode" != ok ]] || { cat "$scratch/output"; exit 1; }
      [[ ! -f "$STARTED_FILE" ]] || { echo 'Invalid download was executed'; exit 1; }
    fi
  done
done
echo 'PASS: both remote loaders, role arguments, HTTP failures and checksum failures.'
