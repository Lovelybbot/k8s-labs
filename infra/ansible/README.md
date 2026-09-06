# Собственный кластер на VM

Плейбуки запускаются из WSL/Linux, где установлены Ansible и SSH. Узлы —
Ubuntu с пользователем `k8s` и доступом sudo; адреса заданы в `inventory.ini`.
Создание VM и установка Ubuntu выполняются отдельно.

## Подготовка контроллера

```bash
ansible-galaxy collection install -r infra/ansible/requirements.yml
ansible -i infra/ansible/inventory.ini all -m ping
```

CDN пакетов Kubernetes недоступен из лабораторных VM, поэтому пакеты и
Calico доставляются с контроллера. Эти файлы не включены в Git.
Пути теперь явно заданы в `group_vars/all.yml` и проверяются до изменения нод.

1. На Ubuntu-контроллере подключите официальный APT-репозиторий нужной
   minor-версии Kubernetes по [инструкции kubeadm](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/).
   Для существующей лаборатории используйте ту же версию, что на узлах;
   эти плейбуки не выполняют обновление кластера.
2. Создайте каталог `~/k8s-debs` и скачайте туда пакеты для архитектуры VM:

   ```bash
   mkdir -p ~/k8s-debs
   cd ~/k8s-debs
   apt-get download kubeadm kubelet kubectl cri-tools kubernetes-cni
   ```

   При нескольких доступных версиях укажите точную версию каждого пакета
   через `имя=версия`, предварительно проверив `apt-cache policy`.
   Остальные зависимости apt устанавливает на VM из Ubuntu-репозиториев;
   полностью изолированная установка без сети этим сценарием не покрывается.

3. Скачайте манифест выбранного фиксированного релиза Calico на контроллер.
   В существующей лаборатории использован `v3.32.1`:

   ```bash
   curl -fL https://raw.githubusercontent.com/projectcalico/calico/v3.32.1/manifests/calico.yaml -o ~/calico.yaml
   ```

   В контейнере `calico-node` включите переменную окружения
   `CALICO_IPV4POOL_CIDR` со значением `10.244.0.0/16` и сохраните файл.
   Значение должно совпадать с `pod_network_cidr` в `group_vars/all.yml`.

## Проверка и запуск

Из корня репозитория:

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/prepare-nodes.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/create-cluster.yml --syntax-check
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/prepare-nodes.yml
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/create-cluster.yml
```

Для другого расположения файлов передавайте одинаковые параметры обоим плейбукам:

```bash
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/prepare-nodes.yml -e k8s_debs_dir=/srv/k8s-debs
ansible-playbook -i infra/ansible/inventory.ini infra/ansible/create-cluster.yml -e calico_manifest_path=/srv/calico.yaml
```

Проверки `creates` защищают повторный init/join и установку пакетов.
Они не заменяют процедуры обновления, сброса или восстановления кластера.
После запуска проверьте `kubectl get nodes -o wide` и `kubectl get pods -A`.
