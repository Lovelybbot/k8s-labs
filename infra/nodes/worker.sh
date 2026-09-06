#!/usr/bin/env bash
set -euo pipefail

main() {
  command -v python3 >/dev/null || { echo 'Install python3 first: sudo apt-get install -y python3' >&2; return 1; }
  local source_path="${BASH_SOURCE[0]:-}" local_dir scratch
  if [[ -n "$source_path" && -f "$source_path" ]]; then
    local_dir="$(cd -- "$(dirname -- "$source_path")" && pwd)"
    if [[ -f "$local_dir/node_setup.py" ]]; then
      python3 "$local_dir/node_setup.py" worker "$@"
      return
    fi
  fi
  command -v curl >/dev/null || { echo 'Install curl first: sudo apt-get install -y curl ca-certificates' >&2; return 1; }
  umask 077
  scratch="$(mktemp -d /tmp/k8s-lab-worker.XXXXXXXX)"
  trap "rm -f -- '$scratch/node_setup.py'; rmdir -- '$scratch'" EXIT
  curl --proto '=https' --tlsv1.2 -fsSL --retry 3 --connect-timeout 15 --max-time 120 \
    https://raw.githubusercontent.com/Lovelybbot/K8s-labs/main/infra/nodes/node_setup.py \
    -o "$scratch/node_setup.py"
  printf '%s  %s\n' '33d61bcbb46eaebcca8de7524b8e211dcb04cbd55786fba3b39ce2dd7a974e46' "$scratch/node_setup.py" | sha256sum --check --status
  python3 "$scratch/node_setup.py" worker "$@"
}

main "$@"
