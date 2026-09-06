#!/usr/bin/env python3
"""Управление лабораторией в текущем kubectl-контексте."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def run_command(cmd):
    """Все относительные пути считаются от корня проекта."""
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    try:
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        return result.returncode == 0, result.stdout, result.stderr
    except OSError as exc:
        return False, "", str(exc)


def require_command(cmd):
    success, stdout, stderr = run_command(cmd)
    if not success:
        raise RuntimeError(stderr.strip() or stdout.strip() or f"Команда завершилась с ошибкой: {cmd}")
    if stdout.strip():
        print(stdout.strip())
    return stdout


def compose_command(*args):
    if run_command(["docker", "compose", "version"])[0]:
        prefix = ["docker", "compose"]
    elif run_command(["docker-compose", "version"])[0]:
        prefix = ["docker-compose"]
    else:
        raise RuntimeError("Docker Compose не найден.")
    return [*prefix, "-p", "k8s-lab", "-f", str(ROOT / "docker-compose.yml"), *args]


def check_kubernetes():
    context = require_command(["kubectl", "config", "current-context"]).strip()
    require_command(["kubectl", "cluster-info"])
    print(f"Kubernetes-контекст: {context}")


def check_manual_ownership():
    # Argo CD иначе восстановит удалённые ресурсы и перезапишет ручные изменения.
    resource_types = require_command(["kubectl", "api-resources", "-o", "name"])
    if "applications.argoproj.io" not in resource_types.splitlines():
        return
    output = require_command([
        "kubectl", "get", "application", "myapp", "-n", "argocd",
        "--ignore-not-found", "-o", "json",
    ])
    if output.strip():
        raise RuntimeError(
            "Приложением myapp управляет Argo CD. Используйте изменения в Git; "
            "для запуска только клиента: python launcher.py --client-start. "
            "Для перехода на ручное управление сначала отключите Application myapp."
        )


def apply_manifest(name):
    require_command(["kubectl", "apply", "-f", str(ROOT / "k8s" / name)])


def deploy_app():
    apply_manifest("redis.yaml")
    require_command([
        "kubectl", "rollout", "status", "statefulset/myapp-redis", "-n", "default", "--timeout=180s",
    ])
    apply_manifest("app-deployment.yaml")
    apply_manifest("app-service.yaml")
    require_command([
        "kubectl", "rollout", "status", "deployment/myapp", "-n", "default", "--timeout=180s",
    ])


def install_monitoring():
    output = require_command(["helm", "list", "-n", "monitoring", "--all", "-o", "json"])
    releases = json.loads(output)
    release = next((item for item in releases if item["name"] == "monitoring"), None)
    if release is not None:
        if release["status"] != "deployed":
            raise RuntimeError(f"Helm monitoring в состоянии {release['status']}; исправьте релиз перед запуском.")
    else:
        require_command([
            "helm", "repo", "add", "prometheus-community",
            "https://prometheus-community.github.io/helm-charts",
        ])
        require_command(["helm", "repo", "update"])
        require_command([
            "helm", "install", "monitoring", "prometheus-community/kube-prometheus-stack",
            "--namespace", "monitoring", "--create-namespace", "--wait", "--timeout", "10m",
            "--set", "grafana.service.type=NodePort",
            "--set", "grafana.service.nodePort=30300",
            "--set", "grafana.adminPassword=admin123",
            "--set", "prometheus.service.type=NodePort",
            "--set", "prometheus.service.nodePort=30900",
        ])
    require_command([
        "kubectl", "wait", "--for=condition=Established",
        "crd/podmonitors.monitoring.coreos.com", "--timeout=120s",
    ])


def install_kubesphere():
    version = json.loads(require_command(["kubectl", "version", "-o", "json"]))["serverVersion"]
    minor = int(version["minor"].rstrip("+"))
    if int(version["major"]) != 1 or not 21 <= minor <= 30:
        print("Предупреждение: KubeSphere 4.1.3 проверен с Kubernetes 1.21–1.30; этот кластер вне диапазона.")
    require_command([
        "helm", "upgrade", "--install", "ks-core",
        str(ROOT / "infra/kubesphere/vendor/ks-core-1.1.5.tgz"),
        "--namespace", "kubesphere-system", "--create-namespace",
        "--values", str(ROOT / "infra/kubesphere/values.yaml"),
        "--wait", "--timeout", "10m",
    ])
    print("ГОТОВО: KubeSphere — http://<IP-ноды>:30880. См. infra/kubesphere/README.md.")


def start_client():
    require_command(compose_command("up", "-d", "--build"))


def stop_client():
    require_command(compose_command("down"))


def clean_partial():
    stop_client()
    for name in ("podmonitor.yaml", "app-deployment.yaml", "app-service.yaml"):
        require_command([
            "kubectl", "delete", "-f", str(ROOT / "k8s" / name), "--ignore-not-found",
        ])
    print("ГОТОВО: API и PodMonitor удалены; Redis с данными и мониторинг сохранены.")


def clean_all():
    clean_partial()
    require_command([
        "kubectl", "delete", "-f", str(ROOT / "k8s/redis.yaml"), "--ignore-not-found",
    ])
    require_command([
        "kubectl", "delete", "-f", str(ROOT / "k8s/grafana-dashboard.yaml"), "--ignore-not-found",
    ])
    require_command(["helm", "uninstall", "monitoring", "-n", "monitoring", "--ignore-not-found"])
    require_command(["kubectl", "delete", "namespace", "monitoring", "--ignore-not-found"])
    print("ГОТОВО: мониторинг и Redis удалены. PVC Redis и KubeSphere сохранены.")


def print_info():
    print("ГОТОВО: ресурсы стенда развёрнуты.")
    print("NodePort: API 30080, Prometheus 30900, Grafana 30300.")
    print("Docker Desktop: localhost; отдельный кластер: IP доступной ноды.")
    print("Grafana при новой установке: admin / admin123.")
    print("Дашборд импортируется sidecar Grafana из ConfigMap myapp-grafana-dashboard.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--start", action="store_true", help="Ручной запуск стенда")
    actions.add_argument("--clean", action="store_true", help="Удалить приложение и клиент")
    actions.add_argument("--clean-all", action="store_true", help="Также удалить namespace monitoring с данными")
    actions.add_argument("--client-start", action="store_true", help="Запустить только клиента")
    actions.add_argument("--client-stop", action="store_true", help="Остановить только клиента")
    actions.add_argument("--kubesphere-install", action="store_true", help="Установить KubeSphere Core отдельно")
    args = parser.parse_args(argv)
    try:
        if args.kubesphere_install:
            check_kubernetes()
            install_kubesphere()
            return 0
        require_command(["docker", "info"])
        if args.client_start:
            start_client()
        elif args.client_stop:
            stop_client()
        else:
            check_kubernetes()
            check_manual_ownership()
            if args.clean_all:
                clean_all()
            elif args.clean:
                clean_partial()
            else:
                install_monitoring()
                deploy_app()
                apply_manifest("podmonitor.yaml")
                apply_manifest("grafana-dashboard.yaml")
                start_client()
                print_info()
    except (RuntimeError, ValueError) as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
