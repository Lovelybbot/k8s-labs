#!/usr/bin/env python3
"""Изолированный локальный стенд kind в WSL2. VM-конфигурации не изменяются."""

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "infra/wsl"
STATE = ROOT / ".state/wsl"
KUBECONFIG = STATE / "kubeconfig"
CLUSTER = "k8s-lab-wsl"
CONTEXT = f"kind-{CLUSTER}"
MONITORING_VERSION = "69.8.2"


class Lab:
    def __init__(self):
        self.env = {**os.environ, "KUBECONFIG": str(KUBECONFIG), "KIND_EXPERIMENTAL_PROVIDER": "docker"}
        # Используем Linux-бинарники, установленные bootstrap.sh, даже при наличии Windows PATH.
        self.env["PATH"] = f"{STATE / 'bin'}{os.pathsep}{self.env.get('PATH', '')}"

    def run(self, *args, capture=False, input=None):
        result = subprocess.run(
            list(map(str, args)), cwd=ROOT, env=self.env, text=True,
            input=input, stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None, check=False,
        )
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).strip() if capture else f"Команда {args[0]} завершилась с кодом {result.returncode}")
        if capture and result.stderr:
            print(result.stderr.strip(), file=sys.stderr)
        return result.stdout.strip() if capture else ""

    def kubectl(self, *args, **kwargs):
        return self.run("kubectl", "--kubeconfig", KUBECONFIG, "--context", CONTEXT, *args, **kwargs)

    def helm(self, *args):
        return self.run("helm", "--kubeconfig", KUBECONFIG, "--kube-context", CONTEXT, *args)

    def check_docker(self):
        if platform.system() != "Linux":
            raise RuntimeError("Запускайте профиль из Ubuntu WSL2: python3 infra/wsl/lab.py up")
        if self.env.get("DOCKER_CONTEXT") or not self.env.get("DOCKER_HOST"):
            endpoint = self.run("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", capture=True)
        else:
            endpoint = self.env["DOCKER_HOST"]
        if not endpoint.startswith("unix://"):
            raise RuntimeError("Для WSL-профиля нужен локальный Docker socket; удалённый Docker не используется.")
        self.run("docker", "info", "--format", "Docker {{.ServerVersion}}")

    def select_cluster(self, create=False):
        self.check_docker()
        STATE.mkdir(parents=True, exist_ok=True)
        clusters = self.run("kind", "get", "clusters", capture=True).splitlines()
        if CLUSTER not in clusters:
            if not create:
                raise RuntimeError(f"Кластер {CLUSTER} ещё не создан. Выполните up.")
            self.run(
                "kind", "create", "cluster", "--name", CLUSTER,
                "--config", PROFILE / "kind.yaml", "--kubeconfig", KUBECONFIG, "--wait", "180s",
            )
        # Экспорт из именованного kind-кластера исключает обращение к VM-контекстам.
        self.run("kind", "export", "kubeconfig", "--name", CLUSTER, "--kubeconfig", KUBECONFIG)
        self.kubectl("cluster-info")

    def apply(self, path):
        self.kubectl("apply", "-f", path)

    def local_deployment(self, source, container, image):
        rendered = self.kubectl(
            "set", "image", "--local", "-f", source, f"{container}={image}", "-o", "yaml", capture=True,
        )
        self.kubectl("apply", "-f", "-", input=rendered)

    def up(self):
        self.select_cluster(create=True)
        self.kubectl("wait", "--for=condition=Ready", "nodes", "--all", "--timeout=180s")
        classes = json.loads(self.kubectl("get", "storageclass", "-o", "json", capture=True))["items"]
        if not any(item["metadata"].get("annotations", {}).get(
            "storageclass.kubernetes.io/is-default-class") == "true" for item in classes):
            raise RuntimeError("В kind отсутствует ожидаемый default StorageClass standard.")
        build_id = uuid.uuid4().hex[:12]
        api_image, client_image = f"myapp:wsl-{build_id}", f"integration-client:wsl-{build_id}"
        for folder, image in (("app", api_image), ("integration", client_image)):
            self.run("docker", "build", "-t", image, ROOT / folder)
            self.run("kind", "load", "docker-image", image, "--name", CLUSTER)

        self.apply(ROOT / "k8s/redis.yaml")
        self.kubectl("rollout", "status", "statefulset/myapp-redis", "-n", "default", "--timeout=180s")
        self.local_deployment(ROOT / "k8s/app-deployment.yaml", "myapp", api_image)
        self.apply(ROOT / "k8s/app-service.yaml")
        self.kubectl("rollout", "status", "deployment/myapp", "-n", "default", "--timeout=180s")

        # URL закреплён на версии; не меняет пользовательские Helm repositories.
        self.helm(
            "upgrade", "--install", "monitoring",
            f"https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-{MONITORING_VERSION}/kube-prometheus-stack-{MONITORING_VERSION}.tgz",
            "--namespace", "monitoring", "--create-namespace",
            "--values", PROFILE / "monitoring-values.yaml", "--wait", "--timeout", "10m",
        )
        self.kubectl("wait", "--for=condition=Established", "crd/podmonitors.monitoring.coreos.com", "--timeout=120s")
        self.apply(ROOT / "k8s/podmonitor.yaml")
        self.apply(ROOT / "k8s/grafana-dashboard.yaml")
        self.local_deployment(PROFILE / "client.yaml", "client", client_image)
        self.kubectl("rollout", "status", "deployment/wsl-traffic", "--timeout=180s")
        self.helm(
            "upgrade", "--install", "ks-core", ROOT / "infra/kubesphere/vendor/ks-core-1.1.5.tgz",
            "--namespace", "kubesphere-system", "--create-namespace",
            "--values", ROOT / "infra/kubesphere/values.yaml",
            "--values", PROFILE / "kubesphere-values.yaml", "--wait", "--timeout", "10m",
        )
        self.smoke()
        self.status()

    def smoke(self):
        base = "http://127.0.0.1:18080"

        def request(path, data=None):
            payload = None if data is None else json.dumps(data).encode()
            req = urllib.request.Request(base + path, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)

        if request("/api/v1/ready").get("redis") != "ok":
            raise RuntimeError("API не подтвердил готовность Redis")
        data = {"source": "wsl-smoke", "token": uuid.uuid4().hex}
        created = request("/api/v1/records", data)
        if request(f"/api/v1/records/{created['id']}")["data"] != data:
            raise RuntimeError("Прочитанная запись Redis отличается от сохранённой")
        print(f"Проверка API → Redis → API пройдена, запись {created['id']}.")

    def status(self):
        self.kubectl("get", "pods", "-A")
        print("API / Swagger: http://localhost:18080/docs")
        print("Prometheus: http://localhost:19090")
        print("Grafana: http://localhost:13000 (admin / admin123)")
        print("KubeSphere: http://localhost:18880 (admin / P@88w0rd; смените пароль)")
        print(f"Отдельный kubeconfig: {KUBECONFIG}")

    def delete(self):
        self.check_docker()
        # Удаление явно ограничено этим именем; остальные kind-кластеры и VM не затрагиваются.
        self.run("kind", "delete", "cluster", "--name", CLUSTER, "--kubeconfig", KUBECONFIG)
        print("Локальный кластер удалён вместе с Redis PVC. Образы Docker сохранены.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "status", "smoke", "delete"])
    args = parser.parse_args(argv)
    lab = Lab()
    try:
        if args.action == "up":
            lab.up()
        elif args.action == "delete":
            lab.delete()
        else:
            lab.select_cluster()
            getattr(lab, args.action)()
    except (OSError, subprocess.CalledProcessError, ValueError, RuntimeError) as exc:
        print(f"Ошибка WSL-стенда: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
