# Kubernetes Lab

Учебная DevOps-лаборатория: тестовый FastAPI-сервис, Kubernetes, Prometheus,
Grafana, CI в GitHub Actions и GitOps-доставка через Argo CD.
Собственный кластер на Ubuntu VM подготавливается Ansible-плейбуками.

Для подготовки одной чистой Ubuntu VM непосредственно на ней доступны
[два скрипта master/worker](infra/nodes/README.md): первый master,
добавочный master и worker с автоматической установкой зависимостей.

Для тестирования на одном компьютере есть отдельный
[вариант Ubuntu WSL2 + kind](infra/wsl/README.md). Он запускает API, Redis,
мониторинг и KubeSphere с отдельными портами и kubeconfig, сохраняя вариант
развёртывания на VM.

## Как работает стенд

```text
Git push → GitHub Actions → Docker-образ в GHCR
                         → SHA образа в Deployment → Argo CD → Kubernetes
Клиент / генератор нагрузки → API → /metrics → Prometheus → Grafana
```

API содержит демонстрационные `/api/v1/data` и постоянные `/api/v1/records`.
Первый набор генерирует тестовые данные для нагрузки, второй сохраняет JSON
в Redis. Обе реплики API используют общее хранилище.

## Структура

| Путь | Назначение |
|---|---|
| `app/` | API, Dockerfile, зависимости, тесты |
| `k8s/` | Deployment, Service, PodMonitor и ConfigMap дашборда |
| `argocd/application.yaml` | GitOps-приложение, следящее за `k8s/` в `main` |
| `.github/workflows/ci.yml` | Проверки, сборка, GHCR, Trivy, обновление Deployment |
| `infra/ansible/` | Подготовка узлов и создание kubeadm-кластера |
| `infra/nodes/` | Скрипты настройки чистой VM как master или worker |
| `infra/kubesphere/` | KubeSphere Core: настройки, локальный chart, инструкция |
| `infra/wsl/` | Изолированный локальный вариант WSL2 + kind |
| `k8s/redis.yaml` | Redis, внутренний Service, постоянный том и NetworkPolicy |
| `integration/client.py` | Генератор периодических запросов и чтение Prometheus |
| `docker-compose.yml` | Запуск интеграционного клиента |
| `launcher.py` / `launcher_gui.py` | CLI и графическое управление стендом |
| `generate_traffic.py` | Графический многопоточный генератор нагрузки |
| `tests/` | Тесты запускатора без доступа к кластеру |

## Ручной запуск

Нужны Docker, Compose v2 (или `docker-compose`), kubectl, Helm и доступный
Kubernetes-кластер. В Docker-образе и CI используется Python 3.11.
Для GUI нужен Tkinter (на Ubuntu: `sudo apt install python3-tk`).

Запускатор работает с **текущим kubectl-контекстом**. Он не создаёт кластер
и не переключает контекст по операционной системе.

```bash
kubectl config current-context
kubectl cluster-info
python launcher.py --start
```

Запуск устанавливает `kube-prometheus-stack`, если релиза `monitoring` ещё
нет, ожидает готовности, разворачивает Redis и API из GHCR, применяет PodMonitor
и ConfigMap дашборда, собирает и запускает клиента. Образ API локально
не собирается. Ошибка любого этапа завершает запуск с ненулевым кодом.

Дашборд определён только в `k8s/grafana-dashboard.yaml`; его импортирует
sidecar Grafana по метке `grafana_dashboard: "1"`. В существующей установке
Grafana должен быть включён этот sidecar с доступом к namespace `monitoring`
и настроен источник данных Prometheus по умолчанию.

| Сервис | Docker Desktop | Отдельный кластер |
|---|---|---|
| API / Swagger | http://localhost:30080/docs | `http://<IP-ноды>:30080/docs` |
| Prometheus | http://localhost:30900 | `http://<IP-ноды>:30900` |
| Grafana | http://localhost:30300 | `http://<IP-ноды>:30300` |
| KubeSphere (отдельная установка) | http://localhost:30880 | `http://<IP-ноды>:30880` |

При новой установке через launcher Grafana получает учебные учётные данные
`admin / admin123`. Существующий релиз и его пароль не перезаписываются.
Для Minikube доступность NodePort зависит от драйвера: используйте
`minikube service myapp-nodeport --url` для получения адреса API.

## GitOps

CI запускает Ruff, тесты API, тесты запускатора и проверку манифестов.
После push в `main` или тега `v*` он публикует образ в GHCR и запускает Trivy.
Отчёт HIGH/CRITICAL информационный; исправимые CRITICAL останавливают
дальнейшую доставку. Образ к этому моменту уже опубликован.

После успешной сборки `main` job `update-manifest` коммитит SHA образа
в Deployment. Argo CD автоматически применяет изменения, удаляет
исчезнувшие из Git ресурсы и исправляет ручные отклонения.

Для этого пути заранее установите Argo CD и мониторинг, включая CRD
PodMonitor и namespace `monitoring`, затем примените:

```bash
kubectl apply -f argocd/application.yaml
```

Application указывает на `Lovelybbot/K8s-labs`; для форка измените адрес
репозитория в Application и имя образа в CI/Deployment.
При существующем Application `myapp` в namespace `argocd` launcher
не выполняет ручной запуск и очистку ресурсов: ими управляет Git.
Клиент запускается отдельно через `--client-start`.

## Клиент и нагрузка

```bash
python -m pip install -r requirements.txt
python generate_traffic.py
python launcher_gui.py
python launcher.py --client-start
python launcher.py --client-stop
docker compose -p k8s-lab logs -f
```

Python-зависимости из корневого requirements нужны GUI-генератору и клиенту
при запуске без контейнера; CLI launcher использует стандартную библиотеку.

Compose обращается к хосту через `host.docker.internal`. Для отдельного
кластера задайте адреса, доступные **из контейнера клиента**.
Например, в PowerShell:

```powershell
$env:APP_URL = "http://192.168.0.201:30080"
$env:PROMETHEUS_URL = "http://192.168.0.201:30900"
$env:GRAFANA_URL = "http://192.168.0.201:30300"
$env:KUBESPHERE_URL = "http://192.168.0.201:30880"
python launcher.py --client-start
python generate_traffic.py
```

В Bash используйте `export APP_URL=...` и аналогично для остальных адресов.
Compose также читает эти переменные из `.env`. Генератор нагрузки и Python-клиент
читают переменные окружения процесса. Старый путь `integration/docker-compose.yml`
наследует настройки корневого Compose; используйте одинаковое имя проекта
`-p k8s-lab` для запуска и остановки.

## API и метрики

| Метод и путь | Поведение |
|---|---|
| `GET /api/v1/health` | `{"status":"healthy"}` |
| `GET /api/v1/ready` | Готовность API и проверка подключения Redis; 503 при ошибке |
| `POST /api/v1/data` | Имитация обработки JSON с неблокирующей задержкой 10–100 мс |
| `GET /api/v1/data/{item_id}` | Генерирует запись с целочисленным ID |
| `GET /api/v1/data?limit=10&offset=0` | Срез 100 демонстрационных записей; limit 1–100, offset ≥ 0 |
| `GET /metrics` | Метрики в формате Prometheus |
| `POST /api/v1/records` | Сохранить JSON; ответ 201 с `id` и `data` |
| `GET /api/v1/records/{item_id}` | Прочитать сохранённую запись; 404, если её нет |
| `GET /api/v1/records?limit=10&offset=0` | Страница сохранённых записей и фактическое total |

`/docs`, `/redoc` и `/openapi.json` предоставляют документацию API.
При offset ≥ 100 список пуст; total всегда 100.

`http_requests_total` считает запросы по методу и шаблону маршрута,
`http_request_duration_seconds` измеряет время до получения ответа от
обработчика. ID не создают отдельные серии: метка имеет вид
`/api/v1/data/{item_id}`; неизвестные пути объединяются в `unmatched`.
Health-check, readiness и сбор `/metrics` исключены из этих прикладных метрик.

PodMonitor опрашивает обе реплики каждые 15 секунд. Дашборд фильтрует
серии приложения и рассчитывает общий p95 после объединения histogram
buckets обеих реплик. Клиент также показывает сумму счётчиков.
Счётчики сбрасываются при перезапуске процесса; «Всего запросов» не является
постоянным историческим итогом.

## Очистка

```bash
python launcher.py --clean
python launcher.py --clean-all
```

`--clean` останавливает клиента, удаляет API Deployment, Service и PodMonitor,
сохраняет Redis с данными, мониторинг и дашборд. `--clean-all` дополнительно удаляет Redis StatefulSet,
его Service/NetworkPolicy и релиз
monitoring и **весь namespace monitoring с его данными**; этот namespace
должен быть выделен лаборатории. Общая очистка Docker и удаление образов
не выполняются. Ошибки очистки возвращаются вызывающему процессу.
PVC `data-myapp-redis-0` сохраняется даже при `--clean-all`; его удаление —
отдельная операция потери данных. KubeSphere также не удаляется этими командами.

## Redis и KubeSphere

Redis 7.4.11 запускается одним экземпляром: requests 50m CPU / 64Mi RAM,
limits 250m / 256Mi, лимит данных 128 MB, том 1Gi, AOF с fsync раз в секунду.
Это учебная БД без репликации и резервного копирования. При аварийном завершении
возможна потеря последних записей примерно за секунду. Перезапуск Pod сохраняет
данные на PVC; потеря самого тома — нет. `noeviction` запрещает вытеснение записей:
при нехватке памяти запись возвращает ошибку, а API — 503. Место AOF на диске
тоже ограничено размером тома и требует наблюдения.

Нужен default StorageClass с работающим provisioner; проверьте
`kubectl get storageclass`. На kubeadm он не появляется автоматически.
Без него PVC будет Pending. Redis доступен по ClusterIP `redis:6379`;
NetworkPolicy разрешает входящие подключения только Pod приложения в namespace
default (требуется CNI с поддержкой NetworkPolicy, например используемый Calico).
Аутентификации Redis в этой лабораторной конфигурации нет; наружу порт не опубликован.

API получает `REDIS_URL=redis://redis.default.svc.cluster.local:6379/0`.
Liveness не зависит от Redis, readiness зависит: при недоступной БД Kubernetes
исключит Pod API из Service, но не будет перезапускать его из-за отказа БД.

Пример после доставки нового образа через CI:

```bash
curl -X POST http://localhost:30080/api/v1/records -H "Content-Type: application/json" -d '{"message":"hello"}'
curl http://localhost:30080/api/v1/records/1
curl http://localhost:30080/api/v1/records
```

В GitOps Redis входит в существующий Application `myapp` и разворачивается
раньше API (sync-wave -1). Изменённому readiness нужен новый образ API:
сначала доставьте изменения обычным CI/CD-процессом. Образ со старым SHA
не содержит `/api/v1/ready` и `/api/v1/records`.

KubeSphere устанавливается отдельно:

```bash
python launcher.py --kubesphere-install
```

Подготовка хранилища, совместимость версий и вход в консоль описаны в
[infra/kubesphere/README.md](infra/kubesphere/README.md).

## Проверки

```bash
python -m pip install -r app/requirements.txt -r app/requirements-dev.txt
python -m unittest discover -s tests -v
ruff check launcher.py tests/
cd app
python -m pytest tests/ -v
ruff check .
```

Без запуска Docker Engine можно проверить Compose:
`docker compose -p k8s-lab -f docker-compose.yml config --quiet`.

Настройка собственного кластера, локальные артефакты и команды проверки
Ansible описаны в [infra/ansible/README.md](infra/ansible/README.md).

Тесты Redis локально используют fakeredis. При `TEST_REDIS_URL` дополнительно
проверяется запись и чтение после переподключения к настоящему Redis;
в CI для этого запускается service-контейнер Redis. Этот тест не проверяет
сохранность PVC после перезапуска Kubernetes Pod.
