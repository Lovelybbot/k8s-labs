#!/usr/bin/env bash
# Linux-инструменты только в .state/wsl/bin; системный PATH не меняется.
set -euo pipefail
case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64) arch=arm64 ;;
  *) echo 'Поддерживаются amd64 и arm64' >&2; exit 1 ;;
esac
for tool in curl sha256sum tar python3 docker; do
  command -v "$tool" >/dev/null || { echo "Нужен $tool" >&2; exit 1; }
done
project_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
target="$project_root/.state/wsl/bin"
mkdir -p "$target"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
download() {
  curl -fsSL --connect-timeout 15 --max-time 300 --retry 3 "$1" -o "$2"
}

echo 'Скачивание kind 0.27.0...'
download "https://github.com/kubernetes-sigs/kind/releases/download/v0.27.0/kind-linux-$arch" kind
download "https://github.com/kubernetes-sigs/kind/releases/download/v0.27.0/kind-linux-$arch.sha256sum" kind.sha256sum
printf '%s  kind\n' "$(cut -d ' ' -f 1 kind.sha256sum)" | sha256sum -c -
install -m 0755 kind "$target/kind"

echo 'Скачивание kubectl 1.30.10...'
download "https://dl.k8s.io/release/v1.30.10/bin/linux/$arch/kubectl" kubectl
download "https://dl.k8s.io/release/v1.30.10/bin/linux/$arch/kubectl.sha256" kubectl.sha256
printf '%s  kubectl\n' "$(cat kubectl.sha256)" | sha256sum -c -
install -m 0755 kubectl "$target/kubectl"

echo 'Скачивание Helm 3.17.3...'
download "https://get.helm.sh/helm-v3.17.3-linux-$arch.tar.gz" helm.tar.gz
download "https://get.helm.sh/helm-v3.17.3-linux-$arch.tar.gz.sha256sum" helm.sha256sum
printf '%s  helm.tar.gz\n' "$(cut -d ' ' -f 1 helm.sha256sum)" | sha256sum -c -
tar -xzf helm.tar.gz "linux-$arch/helm"
install -m 0755 "linux-$arch/helm" "$target/helm"
echo 'Готово. Запуск: python3 infra/wsl/lab.py up'
