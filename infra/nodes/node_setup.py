#!/usr/bin/env python3
"""Bootstrap a fresh Ubuntu VM; never reset or upgrade an existing Kubernetes node."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import getpass
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import subprocess
import sys
import tempfile

DEFAULT_VERSION = "1.36.2"
CALICO_VERSION = "v3.32.1"
CRI = "unix:///run/containerd/containerd.sock"
STATE = Path("/var/lib/k8s-lab-bootstrap")
ADMIN = "/etc/kubernetes/admin.conf"
API = "kubeadm.k8s.io/v1beta4"


def run(*args, input=None, quiet=False):
    result = subprocess.run(
        list(map(str, args)), input=input, text=True, check=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
    )
    if not quiet and result.stdout:
        print(result.stdout, end="", flush=True)
    if result.returncode:
        if quiet:
            private_write(STATE / "last-error.log", result.stdout)
        raise RuntimeError(f"{args[0]} failed ({result.returncode})."
                           + (f" Details: {STATE}/last-error.log (root only)." if quiet else ""))
    return result.stdout.strip()


def private_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Refuse symlinks rather than following them with root privileges.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(text)


def write_config(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"Refusing symlink: {path}")
    path.write_text(text, encoding="utf-8")
    path.chmod(0o644)


def endpoint(value):
    host, sep, port = value.rpartition(":")
    if not sep or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host):
        raise ValueError("Endpoint must be an IPv4 address or DNS name followed by :port")
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid endpoint port")
    return value


def version(value):
    if not re.fullmatch(r"1\.\d+\.\d+", value) or int(value.split(".")[1]) < 31:
        raise ValueError("Use an explicit Kubernetes version >= 1.31.0 (kubeadm v1beta4)")
    return value


def validate_bundle(data, role):
    if not isinstance(data, dict):
        raise ValueError("Join data must be a JSON object")
    endpoint(data["endpoint"])
    version(data["version"])
    if not re.fullmatch(r"[a-z0-9]{6}\.[a-z0-9]{16}", data["token"]):
        raise ValueError("Invalid join token")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", data["ca_hash"]):
        raise ValueError("Invalid CA public-key hash")
    if datetime.fromisoformat(data["expires_at"]) <= datetime.now(timezone.utc):
        raise ValueError("Join file expired; run master.sh --export-join on an existing master")
    if role == "master" and not re.fullmatch(r"[a-f0-9]{64}", data.get("certificate_key", "")):
        raise ValueError("Additional master requires master.join.json with certificate_key")
    return data


def load_bundle(path, role):
    path = Path(path)
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("Join file must be private: chmod 600 <file>")
    return validate_bundle(json.loads(path.read_text(encoding="utf-8")), role)


def prompt_bundle(role):
    # Open the terminal directly: stdin may carry a curl | bash script.
    # Do not fall back to echoed stdin for these credentials.
    with open("/dev/tty", "r+") as terminal:
        raw = getpass.getpass("Paste one-line join JSON (hidden), then Enter: ", stream=terminal)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("Invalid join JSON; paste the complete single-line object") from None
    return validate_bundle(data, role)


def registration(args):
    return {"name": args.node_name, "criSocket": CRI,
            "kubeletExtraArgs": [{"name": "node-ip", "value": args.node_ip}]}


def join_config(args, bundle):
    config = {"apiVersion": API, "kind": "JoinConfiguration",
              "nodeRegistration": registration(args),
              "discovery": {"bootstrapToken": {
                  "apiServerEndpoint": bundle["endpoint"], "token": bundle["token"],
                  "caCertHashes": [bundle["ca_hash"]]}}}
    if args.role == "master":
        config["controlPlane"] = {
            "localAPIEndpoint": {"advertiseAddress": args.node_ip, "bindPort": 6443},
            "certificateKey": bundle["certificate_key"],
        }
    return config


def init_config(args):
    return [
        {"apiVersion": API, "kind": "InitConfiguration",
         "nodeRegistration": registration(args),
         "localAPIEndpoint": {"advertiseAddress": args.node_ip, "bindPort": 6443}},
        {"apiVersion": API, "kind": "ClusterConfiguration",
         "kubernetesVersion": "v" + args.version, "controlPlaneEndpoint": args.endpoint,
         "networking": {"podSubnet": args.pod_cidr, "serviceSubnet": args.service_cidr}},
        {"apiVersion": "kubelet.config.k8s.io/v1beta1", "kind": "KubeletConfiguration",
         "cgroupDriver": "systemd"},
    ]


def validate(args):
    if args.export_join:
        if args.role != "master" or args.join_file or args.join_prompt:
            raise ValueError("--export-join is only for an existing master, without --join-file")
        return None
    if not args.node_ip:
        raise ValueError("--node-ip is required: stable private IPv4 address assigned to this VM")
    ip = ipaddress.IPv4Address(args.node_ip)
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        raise ValueError("--node-ip must be a unicast address reachable by other nodes")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,61}[a-z0-9])?", args.node_name):
        raise ValueError("Use a unique DNS-compatible --node-name, up to 63 characters")
    if args.role == "worker" and not (args.join_file or args.join_prompt):
        raise ValueError("Worker requires --join-file worker.join.json or --join-prompt")
    bundle = prompt_bundle(args.role) if args.join_prompt else (load_bundle(args.join_file, args.role) if args.join_file else None)
    if bundle:
        if args.version and args.version != bundle["version"]:
            raise ValueError("Requested version differs from the join file")
        if args.endpoint and args.endpoint != bundle["endpoint"]:
            raise ValueError("Requested endpoint differs from the join file")
        if args.calico_manifest:
            raise ValueError("--calico-manifest is only for the first master; joining nodes inherit the cluster CNI")
        args.version = bundle["version"]
        args.endpoint = bundle["endpoint"]
    else:
        args.version = args.version or DEFAULT_VERSION
        args.endpoint = args.endpoint or f"{args.node_ip}:6443"
        pod, service = ipaddress.IPv4Network(args.pod_cidr), ipaddress.IPv4Network(args.service_cidr)
        if pod.overlaps(service) or ip in pod or ip in service:
            raise ValueError("Pod/Service CIDRs must not overlap each other or the node address")
    version(args.version)
    endpoint(args.endpoint)
    if args.debs_dir and not list(Path(args.debs_dir).glob("*.deb")):
        raise ValueError("--debs-dir contains no .deb packages")
    if args.calico_manifest and not Path(args.calico_manifest).is_file():
        raise ValueError("--calico-manifest does not exist")
    return bundle


def preflight(args):
    if platform.system() != "Linux" or os.geteuid() != 0:
        raise ValueError("Run with sudo on the target Ubuntu VM (not on Windows/WSL)")
    if "microsoft" in platform.release().lower():
        raise ValueError("WSL is not a target VM. Use infra/wsl/lab.py there")
    release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    if release.get("ID", "").strip('"') != "ubuntu" or release.get("VERSION_ID", "").strip('"') not in {"22.04", "24.04"}:
        raise ValueError("Supported targets: Ubuntu Server 22.04 / 24.04")
    if not Path("/run/systemd/system").is_dir():
        raise ValueError("A VM booted with systemd is required")
    if args.export_join:
        if not Path(ADMIN).is_file():
            raise ValueError("No admin.conf: --export-join requires an existing master")
        return
    for marker in ("/etc/kubernetes/kubelet.conf", ADMIN, "/var/lib/etcd/member"):
        if Path(marker).exists():
            raise ValueError(f"Existing/partially configured node detected ({marker}); no reset or upgrade performed")
    for folder in ("/etc/kubernetes/manifests", "/etc/cni/net.d"):
        if Path(folder).exists() and any(Path(folder).iterdir()):
            raise ValueError(f"Existing configuration in {folder}; use a fresh VM")
    if Path("/var/run/docker.sock").exists():
        raise ValueError("Docker is already running; use a fresh dedicated VM")
    addresses = json.loads(run("ip", "-j", "-4", "address", "show", quiet=True))
    if args.node_ip not in {a["local"] for dev in addresses for a in dev.get("addr_info", [])}:
        raise ValueError("--node-ip is not assigned to an interface on this VM")
    if not (args.join_file or args.join_prompt):
        for dev in addresses:
            for addr in dev.get("addr_info", []):
                subnet = ipaddress.IPv4Network(f"{addr['local']}/{addr['prefixlen']}", strict=False)
                if any(subnet.overlaps(ipaddress.IPv4Network(cidr)) for cidr in (args.pod_cidr, args.service_cidr)):
                    raise ValueError("Pod/Service CIDR overlaps a local interface subnet; choose different CIDRs")
    # Check connectivity before changing the OS. Initial master may use an LB not listening yet.
    if args.join_file or args.join_prompt:
        host, port = args.endpoint.rsplit(":", 1)
        with socket.create_connection((host, int(port)), timeout=10):
            pass


def install(args):
    print("Preparing Ubuntu and installing containerd / Kubernetes...", flush=True)
    run("apt-get", "update")
    run("apt-get", "install", "-y", "ca-certificates", "curl", "gpg", "containerd", "python3-yaml", "openssl")
    if args.debs_dir:
        debs = sorted(Path(args.debs_dir).resolve().glob("*.deb"))
        found = {}
        for deb in debs:
            fields = run("dpkg-deb", "-f", deb, "Package", "Version", quiet=True).splitlines()
            metadata = dict(line.split(": ", 1) for line in fields)
            if metadata["Package"] in {"kubeadm", "kubelet", "kubectl"}:
                found[metadata["Package"]] = metadata["Version"]
        if set(found) != {"kubeadm", "kubelet", "kubectl"} or any(v.split("-", 1)[0] != args.version for v in found.values()):
            raise ValueError("Local .deb set must include kubeadm/kubelet/kubectl at the requested version")
        run("apt-get", "install", "-y", *debs)
    else:
        minor = ".".join(args.version.split(".")[:2])
        url = f"https://pkgs.k8s.io/core:/stable:/v{minor}/deb/"
        key = STATE / "Release.key"
        run("curl", "-fsSL", "--retry", "3", "--connect-timeout", "15", "--max-time", "120", url + "Release.key", "-o", key)
        Path("/etc/apt/keyrings").mkdir(parents=True, exist_ok=True)
        run("gpg", "--batch", "--yes", "--dearmor", "-o", "/etc/apt/keyrings/k8s-lab.gpg", key)
        Path("/etc/apt/keyrings/k8s-lab.gpg").chmod(0o644)
        write_config("/etc/apt/sources.list.d/k8s-lab.list", f"deb [signed-by=/etc/apt/keyrings/k8s-lab.gpg] {url} /\n")
        run("apt-get", "update")
        packages = []
        for name in ("kubeadm", "kubelet", "kubectl"):
            versions = [line.split("|")[1].strip() for line in run("apt-cache", "madison", name, quiet=True).splitlines() if "|" in line]
            exact = next((v for v in versions if v.split("-", 1)[0] == args.version), None)
            if exact is None:
                raise ValueError(f"{name} {args.version} is unavailable in the configured repository")
            packages.append(f"{name}={exact}")
        run("apt-get", "install", "-y", *packages)
    run("apt-mark", "hold", "kubeadm", "kubelet", "kubectl")
    run("swapoff", "-a")
    fstab = Path("/etc/fstab")
    if not (STATE / "fstab.before").exists():
        private_write(STATE / "fstab.before", fstab.read_text())
    lines = fstab.read_text().splitlines()
    write_config(fstab, "\n".join("# k8s-lab: " + line if not line.lstrip().startswith("#") and len(line.split()) >= 3 and line.split()[2] == "swap" else line for line in lines) + "\n")
    # Native systemd swap units also need disabling; fstab alone is insufficient.
    units = run("systemctl", "list-units", "--type=swap", "--all", "--no-legend", "--plain", quiet=True)
    for line in units.splitlines():
        unit = line.split()[0]
        if unit.endswith(".swap"):
            run("systemctl", "mask", unit)
    write_config("/etc/modules-load.d/k8s-lab.conf", "overlay\nbr_netfilter\n")
    for module in ("overlay", "br_netfilter"):
        run("modprobe", module)
    write_config("/etc/sysctl.d/99-k8s-lab.conf", "net.bridge.bridge-nf-call-iptables = 1\nnet.bridge.bridge-nf-call-ip6tables = 1\nnet.ipv4.ip_forward = 1\n")
    run("sysctl", "-p", "/etc/sysctl.d/99-k8s-lab.conf")
    config_path = Path("/etc/containerd/config.toml")
    if config_path.exists() and not (STATE / "containerd.before.toml").exists():
        private_write(STATE / "containerd.before.toml", config_path.read_text())
    config = run("containerd", "config", "default", quiet=True)
    config, count = re.subn(r"SystemdCgroup\s*=\s*false", "SystemdCgroup = true", config)
    if count == 0:
        raise ValueError("Unexpected containerd default config; SystemdCgroup option missing")
    write_config(config_path, config)
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", "containerd")
    run("systemctl", "restart", "containerd")
    run("crictl", "--runtime-endpoint", CRI, "info", quiet=True)
    run("systemctl", "enable", "kubelet")


def prepare_calico(args):
    import yaml  # Installed from Ubuntu's python3-yaml package, never pip as root.

    source = Path(args.calico_manifest) if args.calico_manifest else STATE / "calico-upstream.yaml"
    if not args.calico_manifest:
        run("curl", "-fsSL", "--retry", "3", "--connect-timeout", "15", "--max-time", "180",
            f"https://raw.githubusercontent.com/projectcalico/calico/{CALICO_VERSION}/manifests/calico.yaml", "-o", source)
    docs = [doc for doc in yaml.safe_load_all(source.read_text()) if doc]
    ds = [d for d in docs if d.get("kind") == "DaemonSet" and d["metadata"]["name"] == "calico-node"]
    if len(ds) != 1:
        raise ValueError("Expected one calico-node DaemonSet in Calico manifest")
    container = next(c for c in ds[0]["spec"]["template"]["spec"]["containers"] if c["name"] == "calico-node")
    env = container.setdefault("env", [])
    for name, value in (("CALICO_IPV4POOL_CIDR", args.pod_cidr), ("IP_AUTODETECTION_METHOD", "kubernetes-internal-ip")):
        env[:] = [item for item in env if item["name"] != name]
        env.append({"name": name, "value": value})
    target = STATE / "calico.yaml"
    write_config(target, yaml.safe_dump_all(docs, sort_keys=False))
    return target


def kubectl(*args):
    return run("kubectl", "--kubeconfig", ADMIN, *args, quiet=True)


def export_join():
    import yaml

    cluster = yaml.safe_load(json.loads(kubectl("-n", "kube-system", "get", "configmap", "kubeadm-config", "-o", "json"))["data"]["ClusterConfiguration"])
    address = cluster.get("controlPlaneEndpoint")
    if not address:
        raise ValueError("Cluster has no controlPlaneEndpoint; configure a stable endpoint before using this exporter")
    endpoint(address)
    cluster_version = cluster["kubernetesVersion"].removeprefix("v")
    version(cluster_version)
    # Token and certificate key never appear in terminal output or shell history.
    token = run("kubeadm", "token", "create", "--kubeconfig", ADMIN, "--ttl", "1h", quiet=True)
    key = secrets.token_hex(32)
    with tempfile.TemporaryDirectory(prefix="credentials-", dir=STATE) as temp:
        config = Path(temp) / "upload.yaml"
        private_write(config, json.dumps({"apiVersion": API, "kind": "InitConfiguration", "certificateKey": key}))
        run("kubeadm", "init", "phase", "upload-certs", "--upload-certs", "--config", config, quiet=True)
    pub = run("openssl", "x509", "-pubkey", "-in", "/etc/kubernetes/pki/ca.crt", "-noout", quiet=True)
    der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"], input=pub.encode(), capture_output=True, check=True).stdout
    bundle = {"endpoint": address, "version": cluster_version, "token": token,
              "ca_hash": "sha256:" + hashlib.sha256(der).hexdigest(),
              "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=55)).isoformat()}
    private_write(STATE / "worker.join.json", json.dumps(bundle, indent=2) + "\n")
    private_write(STATE / "master.join.json", json.dumps({**bundle, "certificate_key": key}, indent=2) + "\n")
    print(f"Join files valid for 55 minutes: {STATE}/worker.join.json and master.join.json (0600).")


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("role", choices=["master", "worker"])
    p.add_argument("--node-ip", help="Stable private IPv4 address of THIS VM")
    p.add_argument("--node-name", default=socket.gethostname().lower())
    p.add_argument("--endpoint", help="First master: shared API DNS/VIP:port; defaults to node-ip:6443")
    p.add_argument("--version", help=f"First master: exact Kubernetes version (default {DEFAULT_VERSION})")
    join = p.add_mutually_exclusive_group()
    join.add_argument("--join-file", help="Protected JSON file exported by the first master")
    join.add_argument("--join-prompt", action="store_true", help="Paste one-line join JSON in a hidden terminal prompt; no file transfer")
    p.add_argument("--export-join", action="store_true", help="Existing master: issue fresh join files only")
    p.add_argument("--pod-cidr", default="10.244.0.0/16")
    p.add_argument("--service-cidr", default="10.96.0.0/12")
    p.add_argument("--debs-dir", help="Local Kubernetes .deb packages instead of pkgs.k8s.io; Ubuntu APT still required")
    p.add_argument("--calico-manifest", help="First master: local Calico manifest instead of GitHub download")
    p.add_argument("--dry-run", action="store_true", help="Validate inputs and print plan; no commands/downloads/writes")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        bundle = validate(args)
        if args.dry_run:
            print("DRY RUN: no commands, downloads or system changes.")
            if args.export_join:
                print("Issue worker/master join files on an existing master; token TTL 1h.")
            else:
                print(f"Role={args.role}; node={args.node_name}/{args.node_ip}; Kubernetes={args.version}; API={args.endpoint}")
                print("Check fresh Ubuntu VM -> APT/containerd -> swap/sysctl -> pinned Kubernetes packages")
                print("kubeadm join (CA pinning) -> kubelet" if bundle else "kubeadm init -> Calico -> Ready -> private join files")
            return 0
        preflight(args)
        STATE.mkdir(parents=True, exist_ok=True)
        STATE.chmod(0o700)
        if args.export_join:
            export_join()
            return 0
        install(args)
        calico = prepare_calico(args) if not bundle else None
        documents = [join_config(args, bundle)] if bundle else init_config(args)
        with tempfile.TemporaryDirectory(prefix="kubeadm-", dir=STATE) as temp:
            config = Path(temp) / "config.yaml"
            private_write(config, "\n---\n".join(json.dumps(doc) for doc in documents))
            print("Running kubeadm; sensitive output is suppressed...", flush=True)
            run("kubeadm", "join" if bundle else "init", "--config", config, quiet=True)
        if args.role == "master":
            if calico:
                kubectl("apply", "--server-side", "-f", calico)
            kubectl("wait", "--for=condition=Ready", f"node/{args.node_name}", "--timeout=300s")
            if not bundle:
                export_join()
            print(f"Master Ready. Use: sudo kubectl --kubeconfig {ADMIN} get nodes -o wide")
        else:
            run("systemctl", "is-active", "kubelet")
            run("kubectl", "--kubeconfig", "/etc/kubernetes/kubelet.conf", "wait",
                "--for=condition=Ready", f"node/{args.node_name}", "--timeout=300s", quiet=True)
            print(f"Worker Ready. On a master check: sudo kubectl --kubeconfig {ADMIN} get nodes -o wide")
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as exc:
        # JSON parsing errors/keys must not dump credential file contents.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
