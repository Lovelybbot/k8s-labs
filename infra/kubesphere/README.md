# KubeSphere Core для лаборатории

Подготовлена отдельная установка KubeSphere 4.1.3, chart 1.1.5.
API, Redis приложения и мониторинг продолжает доставлять существующий Argo CD.
KubeSphere устанавливается отдельным Helm-релизом `ks-core` в namespace
`kubesphere-system`. Автоматическая установка при обычном `--start` выключена.

## Совместимость

[Официальные требования](https://www.kubesphere.io/docs/v4.1/03-installation-and-upgrade/01-preparations/01-supported-k8s/)
для KubeSphere 4.1.3 указывают проверенный диапазон Kubernetes 1.21–1.30.
В документации этой лаборатории указан Kubernetes 1.36.2: установка на нём
экспериментальная, без гарантии совместимости. Launcher выводит предупреждение.
В этой работе развёртывание на VM не выполнялось.

## Хранилище и ресурсы

Для **Redis приложения** нужен default StorageClass с работающим provisioner:

```bash
kubectl get storageclass
kubectl get nodes -o wide
```

На kubeadm-кластере из `infra/ansible/` StorageClass автоматически не создаётся.
Перед установкой настройте CSI/provisioner для своих VM и выберите default
StorageClass. Для учебной одноузловой записи допустимо локальное хранилище,
но данные в нём привязаны к узлу. Пример решения —
[Local Path Provisioner](https://github.com/rancher/local-path-provisioner).
Provisioner в эту конфигурацию не включён, поскольку тип дисков и доступное
хранилище выключенного кластера не проверены.

Настройки `values.yaml` отключают HA, телеметрию и каталог расширений.
Дополнительные мониторинг, Jenkins, логирование и другие расширения не устанавливаются.
Основные компоненты Core используют стандартные requests/limits официального chart.
Перед запуском проверьте свободные ресурсы узлов: Core добавляет API server,
controller, console и служебные компоненты к уже работающему мониторингу.

В проверенном рендере этих настроек Core не создаёт PVC и служебный Redis:
они нужны другим режимам и расширениям. Redis приложения разворачивается
независимо в namespace default и запрашивает один том 1Gi.
Если позже включить HA или расширения, требования к хранилищу изменятся.

## Источник chart

`vendor/ks-core-1.1.5.tgz` упакован из каталога `config/ks-core`
[официального тега helm-chart-1.1.5](https://github.com/kubesphere/kubesphere/tree/helm-chart-1.1.5/config/ks-core).
Старые URL `charts.kubesphere.io/main/ks-core-*.tgz` при подготовке вернули
HTML вместо архива, а зеркало — 404. Локальный пакет исключает эту зависимость
при установке, но образы контейнеров по-прежнему скачиваются из registry.
Происхождение, контрольная сумма и лицензия сохранены в `vendor/`.

## Установка

Из корня проекта, после выбора контекста:

```powershell
$env:KUBECONFIG = "$env:USERPROFILE\.kube\config-lab"
kubectl config current-context
python launcher.py --kubesphere-install
```

Эквивалентная команда Helm (без проверки версии Kubernetes в launcher):

```bash
helm upgrade --install ks-core ./infra/kubesphere/vendor/ks-core-1.1.5.tgz --namespace kubesphere-system --create-namespace -f ./infra/kubesphere/values.yaml --wait --timeout 10m
```

Повторный запуск обновляет этот Helm-релиз. Настройки храните в `values.yaml`,
чтобы повторная установка воспроизводила выбранную конфигурацию.

## Проверка и вход

```bash
kubectl get pods,pvc,svc -n kubesphere-system
kubectl get pods,pvc,svc -n default
```

Консоль: `http://<IP-ноды>:30880` (для VM лаборатории —
`http://192.168.0.201:30880`). Начальные учётные данные официального chart:
`admin / P@88w0rd`; смените пароль при первом входе.
Для доступа через localhost:

```bash
kubectl -n kubesphere-system port-forward svc/ks-console 30880:80
```

Для приложения `myapp` используйте KubeSphere для просмотра состояния,
логов и событий. Правки его манифестов делайте через Git: Argo CD откатывает
ручные изменения управляемых ресурсов, включая сделанные в KubeSphere.

`launcher.py --clean` и `--clean-all` не удаляют KubeSphere.
Управление его жизненным циклом выполняется отдельно через Helm; удаление
namespace уничтожает хранящиеся в нём объекты, включая PVC.

## Локальная проверка без кластера

```bash
helm template ks-core ./infra/kubesphere/vendor/ks-core-1.1.5.tgz -n kubesphere-system -f ./infra/kubesphere/values.yaml --kube-version 1.36.2
```

Успешный рендер подтверждает обработку шаблонов, но не совместимость
KubeSphere с API кластера во время работы.
