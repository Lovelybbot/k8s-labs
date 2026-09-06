# Чистая Ubuntu VM → master или worker

Два входных скрипта запускаются **на целевой VM**. Их можно запустить прямо
по ссылке GitHub без переноса файлов проекта и без `git clone`.
Установка VM/Ubuntu и настройка её IP выполняются заранее.

## Запуск по ссылке GitHub

В терминале целевой Ubuntu должны быть `curl`, `ca-certificates`, `python3` и `sudo`.
Если их нет: `sudo apt-get update && sudo apt-get install -y curl ca-certificates python3`.

**Первый master** (замените IP и имя на адрес/имя вашей VM):

```bash
curl -fsSL https://raw.githubusercontent.com/Lovelybbot/K8s-labs/main/infra/nodes/master.sh | sudo bash -s -- --node-ip 192.168.0.201 --node-name master1
```

Для HA добавьте `--endpoint 192.168.0.200:6443`, если этот общий адрес уже
обслуживается вашим балансировщиком. Для предварительного просмотра добавьте
`--dry-run`: код будет скачан и проверен, но установка не выполняется.

**Worker**, без переноса даже join-файла:

```bash
curl -fsSL https://raw.githubusercontent.com/Lovelybbot/K8s-labs/main/infra/nodes/worker.sh | sudo bash -s -- --node-ip 192.168.0.202 --node-name worker1 --join-prompt
```

Скрипт запросит join JSON в скрытом поле терминала. На master выведите его одной строкой:

```bash
sudo python3 -c 'import json; print(json.dumps(json.load(open("/var/lib/k8s-lab-bootstrap/worker.join.json"))))'
```

Скопируйте результат и вставьте в приглашение worker, затем Enter. При вставке
символы не отображаются. Секрет не передаётся в аргументах процесса или команде
shell и не сохраняется загрузчиком в join-файл. Не публикуйте этот JSON:
он содержит временные права подключения к кластеру. На master эта команда
показывает секрет в терминале, поэтому не отправляйте снимок/лог её вывода.

**Дополнительный master**: используйте ссылку `master.sh` с новым IP/именем и
`--join-prompt`; вставьте JSON из `master.join.json` вместо worker-файла.

Новые join-данные после истечения срока можно выпустить также по ссылке:

```bash
curl -fsSL https://raw.githubusercontent.com/Lovelybbot/K8s-labs/main/infra/nodes/master.sh | sudo bash -s -- --export-join
```

Удалённый загрузчик скачивает `node_setup.py` в приватный временный каталог,
проверяет закреплённый SHA256 и запускает выбранную роль. При ошибке HTTP или
несовпадении суммы установка не запускается. После завершения временный код
удаляется. Начальный shell-файл доверяется по HTTPS из данного репозитория;
SHA256 проверяет согласованность модуля с загрузчиком, а не независимую подпись автора.
Если содержимое ветки обновилось между загрузками и суммы расходятся, повторите
команду с актуальным загрузчиком. Обновление `node_setup.py` требует обновить
его SHA256 в обоих shell-файлах; это проверяет тест.

При запуске из клона репозитория скрипты используют соседний `node_setup.py`
без скачивания. Все варианты ниже с локальными файлами также поддерживаются.

- `master.sh`: первый master, добавочный control-plane или выпуск join-файлов.
- `worker.sh`: подготовка и подключение worker к существующему кластеру.

Старые Ansible-плейбуки и WSL-профиль остаются отдельными вариантами.
В WSL эти скрипты разрешают только `--help` / `--dry-run`; установка отклоняется.

## Требования

- Ubuntu Server **22.04 или 24.04**, systemd, Python 3, sudo; отдельная свежая VM.
- Уникальные hostname, IP, MAC и product UUID для каждого узла.
- Стабильный IPv4 на сетевом интерфейсе, доступный остальным узлам.
- Для master минимум 2 CPU и 2 GiB RAM; для полезной нагрузки нужно больше.
- Доступ к Ubuntu APT, `pkgs.k8s.io`, `registry.k8s.io`, GitHub и registry Calico.
- Межузловая сеть и правила firewall должны быть настроены заранее.

По умолчанию первый master устанавливает Kubernetes **1.36.2** и Calico **v3.32.1**,
как в VM-документации лаборатории. Версия пакетов Kubernetes фиксируется через apt hold.
Для присоединяемых узлов версия берётся из join-файла. Это не скрипты обновления.
При выборе другой версии проверьте совместимость с Calico; формат kubeadm v1beta4
требует Kubernetes >= 1.31. KubeSphere 4.1.3 не входит в проверенный диапазон
для 1.36 — этот профиль не меняет данное ограничение и не устанавливает KubeSphere.

## 1. Первый master

Из корня проекта на VM с адресом `192.168.0.201`:

```bash
bash infra/nodes/master.sh --node-ip 192.168.0.201 --node-name k8s-master1 --dry-run
sudo bash infra/nodes/master.sh --node-ip 192.168.0.201 --node-name k8s-master1
```

Скрипт проверяет VM, устанавливает containerd, kubeadm/kubelet/kubectl, отключает
swap, настраивает модули ядра, forwarding и systemd cgroups. Затем выполняет
`kubeadm init`, устанавливает Calico и ждёт Ready этой ноды. Calico использует
IPIP/BGP из стандартного манифеста; Pod CIDR устанавливается явно, адрес узла
выбирается по Kubernetes InternalIP. На master сохраняется стандартный taint:
для приложений и части системных Pod далее нужен worker.

Для будущих нескольких master **сразу задайте общий endpoint**:

```bash
sudo bash infra/nodes/master.sh \
  --node-ip 192.168.0.201 --node-name k8s-master1 \
  --endpoint 192.168.0.200:6443 --version 1.36.2
```

Балансировщик/VIP должен уже направлять API-трафик к этому master.
Скрипт не создаёт HAProxy/Keepalived и не назначает VIP. Без `--endpoint`
общим адресом станет `node-ip:6443`: добавление master само по себе не сделает
этот адрес отказоустойчивым.

## 2. Получить файлы подключения

На первом master после успеха появятся файлы с правами **0600** в каталоге 0700:

```text
/var/lib/k8s-lab-bootstrap/worker.join.json
/var/lib/k8s-lab-bootstrap/master.join.json
```

Они содержат адрес API, версию Kubernetes, временный bootstrap token и SHA256
публичного ключа CA. Только master-файл дополнительно содержит ключ расшифровки
сертификатов control-plane. На экран секреты не выводятся.

Передайте нужный файл на новую VM защищённым способом (например, SCP через
административную учётную запись). Файл на целевой VM должен иметь права 0600.
Рабочая копия может находиться в домашнем каталоге; передавайте абсолютный путь.
Не публикуйте эти файлы: они дают право подключить ноду к кластеру.
`*.join.json` исключены из Git.

Файлы принимаются **55 минут**, токен выдан на час. Для новых файлов на существующем master:

```bash
sudo bash infra/nodes/master.sh --export-join
```

Этот режим не переустанавливает пакеты и не меняет сеть/узел. Он создаёт новый
токен и заново загружает зашифрованные control-plane сертификаты. Предыдущие
worker-токены действуют до истечения TTL; при повторной загрузке сертификатов
используйте свежий master-файл. Выполняйте экспорт после завершения предыдущего join.

## 3. Worker

На новой VM, например `192.168.0.202`, при наличии `/home/k8s/worker.join.json`:

```bash
chmod 600 /home/k8s/worker.join.json
sudo bash infra/nodes/worker.sh \
  --node-ip 192.168.0.202 --node-name k8s-worker1 \
  --join-file /home/k8s/worker.join.json
```

Устанавливаются зависимости и точная версия Kubernetes, выполняется join с
проверкой CA и ожидание Ready с учётными данными kubelet. CNI на worker повторно
не устанавливается: кластерный DaemonSet Calico сам запускается на новой ноде.

## 4. Дополнительный master

На другой чистой VM, например `192.168.0.203`:

```bash
chmod 600 /home/k8s/master.join.json
sudo bash infra/nodes/master.sh \
  --node-ip 192.168.0.203 --node-name k8s-master2 \
  --join-file /home/k8s/master.join.json
```

Это **join --control-plane**, а не создание независимого кластера. kubeadm
скачивает сертификаты и добавляет локальный etcd-участник. Добавляйте master
последовательно; включите новые API-серверы в backend вашего балансировщика.
Для трёх master повторите на третьей VM с другим адресом и именем.

## Если CDN пакетов недоступен

Можно использовать `.deb`, подготовленные по [инструкции Ansible](../ansible/README.md):

```bash
sudo bash infra/nodes/worker.sh \
  --node-ip 192.168.0.202 --node-name k8s-worker1 \
  --join-file /home/k8s/worker.join.json --debs-dir /srv/k8s-debs
```

Каталог должен содержать kubeadm, kubelet, kubectl нужной точной версии,
cri-tools и kubernetes-cni для архитектуры VM. Остальные зависимости всё ещё
требуют Ubuntu APT, а образы — доступа к registry: это не полностью offline-установка.
Для первого master доступен `--calico-manifest /srv/calico.yaml` вместо загрузки
манифеста из GitHub. CIDR и метод определения IP правятся в копии, исходник сохраняется.

## Сеть

Pod CIDR по умолчанию `10.244.0.0/16`, Service CIDR `10.96.0.0/12`.
На первом master можно задать `--pod-cidr` и `--service-cidr`. Они не должны
пересекаться с сетями VM, VPN или другими маршрутизируемыми сетями.
Скрипт проверяет взаимное пересечение и локальные интерфейсы; удалённые маршруты
нужно учитывать самостоятельно.

Разрешите необходимые соединения между доверенными узлами:

| Назначение | Протокол/порт |
|---|---|
| Kubernetes API | TCP 6443 или порт вашего endpoint |
| etcd между master | TCP 2379–2380 |
| kubelet | TCP 10250 |
| Calico BGP | TCP 179 между узлами |
| Calico IPIP | IP protocol **4**, это не TCP-порт |
| NodePort при использовании | Нужные порты диапазона 30000–32767 |

SSH, DNS, NTP и исходящий доступ к пакетам/registry тоже должны работать.
Firewall не отключается и не перенастраивается скриптом. Для сетевой платформы,
которая не пропускает IPIP/BGP, заранее выберите подходящий вариант CNI.

## Проверка, повторный запуск и ограничения

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf get nodes -o wide
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf get pods -A
```

Глобальный пользовательский kubeconfig не переписывается. Команды master
используют явный `/etc/kubernetes/admin.conf`.

Установка отказывается работать, если найдены kubelet.conf, admin.conf, etcd,
существующие static Pod/CNI-конфигурации или работающий Docker. Существующие
узлы не сбрасываются и не обновляются. Если установка прервана после init/join,
разберите состояние, а не запускайте автоматический reset. При ошибках kubeadm
подробности находятся в `/var/lib/k8s-lab-bootstrap/last-error.log` (только root).
Исходные fstab и containerd config сохраняются там же перед изменением.

Например, если init уже прошёл, а установка сети была прервана:

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf apply --server-side -f /var/lib/k8s-lab-bootstrap/calico.yaml
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf get nodes
sudo bash infra/nodes/master.sh --export-join
```

Это сценарий только для уже подготовленного манифеста Calico и успешно
инициализированного master; при других ошибках смотрите лог.

StorageClass, балансировщик, приложения, Redis, KubeSphere и Minecraft в эти
скрипты не входят: результат — настроенная Kubernetes-нода.

## Источники

- [Установка kubeadm](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/)
- [HA-кластер kubeadm](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/high-availability/)
- [Формат kubeadm v1beta4](https://kubernetes.io/docs/reference/config-api/kubeadm-config.v1beta4/)
- [Сетевые требования Calico](https://docs.tigera.io/calico/latest/getting-started/bare-metal/requirements)
