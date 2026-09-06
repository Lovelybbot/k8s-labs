# Отдельный стенд в Ubuntu WSL2

Этот профиль запускает локальный Kubernetes через kind: узел работает
в Docker-контейнере, без отдельных Hyper-V VM для master/worker.
Вариант на VM остаётся в `infra/ansible/`, его GitOps-манифесты — в `k8s/`
и `argocd/`. Профиль WSL использует те же ресурсы API/Redis, но не меняет их файлы.

## Изоляция

- Кластер имеет фиксированное имя `k8s-lab-wsl`.
- Его kubeconfig — `.state/wsl/kubeconfig`, контекст — `kind-k8s-lab-wsl`.
- Все вызовы kubectl/Helm явно указывают этот файл и контекст.
- `~/.kube/config`, `config-lab` и текущий VM-контекст не изменяются.
- Инструменты устанавливаются только в `.state/wsl/bin`; системные версии
  kubectl/Helm остаются прежними.
- Образы API и клиента собираются из текущих файлов, загружаются в kind
  и применяются через stdin. GHCR-тег в `k8s/app-deployment.yaml` не меняется.
- Клиент нагрузки работает в локальном Kubernetes, независимо от VM Compose-клиента.
- Argo CD в этом локальном варианте не устанавливается: тестируется рабочая
  копия проекта, включая ещё не опубликованные изменения.

## Требования

1. Ubuntu на WSL2.
2. Docker Desktop с Linux containers и включённой интеграцией Ubuntu:
   **Settings → Resources → WSL Integration → Ubuntu → Apply**.
   Альтернатива — локальный Docker Engine внутри Ubuntu с доступом к Unix socket.
   Удалённые Docker endpoints скрипт отклоняет.
3. `python3`, `curl`, `tar`, `sha256sum` в Ubuntu и доступ к GitHub,
   Kubernetes/Helm downloads и registry контейнеров.
4. Для полного стенда разумно выделить WSL около 8 GB RAM, 4 CPU и
   несколько GB свободного диска под образы. Это ориентир для лаборатории.

## Первый запуск

Из Windows откройте Ubuntu:

```powershell
wsl -d Ubuntu
```

В Ubuntu перейдите в проект (текущий Windows-путь `C:\k8s-lab_main`):

```bash
cd /mnt/c/k8s-lab_main
bash infra/wsl/bootstrap.sh
python3 infra/wsl/lab.py up
```

Bootstrap скачивает kind 0.27.0, kubectl 1.30.10 и Helm 3.17.3,
проверяет опубликованные SHA256. `up` создаёт kind с закреплённым образом
Kubernetes 1.30.10, собирает API/клиента, запускает Redis, мониторинг
и KubeSphere, затем проверяет запись и чтение через API.

Выбрана ветка Kubernetes 1.30 из проверенного диапазона KubeSphere 4.1.3.
Это изолированный тестовый профиль, не рекомендация обновлять или понижать
версию VM-кластера. Подробности: [релиз kind](https://github.com/kubernetes-sigs/kind/releases/tag/v0.27.0)
и [совместимость KubeSphere](../kubesphere/README.md).

Повторный `up` применяет изменения и пересобирает приложение, сохраняя Redis PVC.
Если запуск прерван из-за сети, исправьте соединение и повторите команду.

## Доступ из Windows

| Сервис | URL |
|---|---|
| API / Swagger | http://localhost:18080/docs |
| Prometheus | http://localhost:19090 |
| Grafana | http://localhost:13000 (`admin / admin123`) |
| KubeSphere | http://localhost:18880 (`admin / P@88w0rd`, сменить при входе) |

Порты отличаются от VM/Docker Desktop варианта. kind публикует их на loopback.
Если localhost из Windows недоступен, проверьте WSL localhost forwarding
и [особенности kind в WSL2](https://kind.sigs.k8s.io/docs/user/using-wsl2/).

Команды управления выполняются из Ubuntu:

```bash
python3 infra/wsl/lab.py status
python3 infra/wsl/lab.py smoke
```

`smoke` создаёт одну запись в Redis и читает её через API. Для ручных запросов:

```bash
curl -X POST http://localhost:18080/api/v1/records -H 'Content-Type: application/json' -d '{"message":"WSL test"}'
curl http://localhost:18080/api/v1/records
```

Для kubectl без изменения глобального контекста:

```bash
.state/wsl/bin/kubectl --kubeconfig .state/wsl/kubeconfig --context kind-k8s-lab-wsl get pods -A
```

## Отличия от VM

kind предоставляет default StorageClass `standard` через local-path-provisioner:
Redis PVC создаётся автоматически. Данные переживают пересоздание Redis Pod,
но находятся внутри контейнера узла kind и теряются при удалении кластера.

Стандартный kindnet не обеспечивает NetworkPolicy: манифест ограничения доступа
к Redis остаётся тем же, но для проверки его исполнения нужен Calico/Cilium.
На VM продолжает использоваться Calico. Локальный Redis не публикуется наружу.

Мониторинг закреплён на chart 69.8.2; отключены Alertmanager, node-exporter
и сбор недоступных метрик control-plane. Настройки VM-мониторинга не изменяются.
История Prometheus/Grafana в этом локальном профиле не хранится на PVC.

Образ `kubesphere/ks-console:v4.1.3` оказался недоступен в Docker Hub.
В WSL используется `kubespheredev/ks-console:v4.1.3-rc.0`, закреплённый по
SHA256 в `kubesphere-values.yaml`. Это предварительная сборка **только консоли**;
API/controller KubeSphere остаются на 4.1.3. Базовые настройки KubeSphere
для VM этим файлом не переопределяются.

## Удаление только локального стенда

```bash
python3 infra/wsl/lab.py delete
```

Команда удаляет **только `k8s-lab-wsl`**, включая его Redis и данные PVC.
Docker-образы, другие kind-кластеры и VM остаются на месте. Общий Docker prune
не вызывается. Для VM продолжайте пользоваться прежними Ansible/Argo CD
и `launcher.py`; для WSL используйте команды этого профиля.
