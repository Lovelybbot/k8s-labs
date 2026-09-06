"""Bootstrap safety and kubeadm configuration tests; never modify the host."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("node_setup", Path(__file__).resolve().parents[1] / "infra/nodes/node_setup.py")
node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(node)


class NodeSetupTests(unittest.TestCase):
    def test_remote_loaders_pin_current_python_module(self):
        folder = Path(node.__file__).parent
        digest = hashlib.sha256((folder / "node_setup.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for role in ("master", "worker"):
            script = (folder / f"{role}.sh").read_text()
            self.assertIn(digest, script)
            self.assertIn("sha256sum --check --status", script)

    def bundle(self):
        return {"endpoint": "api.lab.example:6443", "version": "1.36.2",
                "token": "abcdef.0123456789abcdef", "ca_hash": "sha256:" + "a" * 64,
                "certificate_key": "b" * 64,
                "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()}

    def args(self, *extra):
        return node.parser().parse_args(["master", "--node-ip", "192.168.0.201", "--node-name", "master1", *extra])

    def test_initial_master_uses_shared_endpoint_and_systemd(self):
        args = self.args("--endpoint", "api.lab.example:6443")
        node.validate(args)
        init, cluster, kubelet = node.init_config(args)
        self.assertEqual(cluster["controlPlaneEndpoint"], "api.lab.example:6443")
        self.assertEqual(init["localAPIEndpoint"]["advertiseAddress"], "192.168.0.201")
        self.assertEqual(kubelet["cgroupDriver"], "systemd")

    def test_worker_never_receives_control_plane_key(self):
        args = self.args()
        args.role = "worker"
        config = node.join_config(args, self.bundle())
        self.assertNotIn("controlPlane", config)
        self.assertNotIn("certificateKey", json.dumps(config))
        self.assertEqual(config["discovery"]["bootstrapToken"]["caCertHashes"], ["sha256:" + "a" * 64])
        self.assertNotIn("unsafeSkipCAVerification", json.dumps(config))

    def test_additional_master_joins_existing_cluster(self):
        config = node.join_config(self.args(), self.bundle())
        self.assertEqual(config["kind"], "JoinConfiguration")
        self.assertEqual(config["controlPlane"]["certificateKey"], "b" * 64)

    def test_expired_or_worker_only_bundle_cannot_join_master(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.join.json"
            data = self.bundle()
            data["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            path.write_text(json.dumps(data))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "expired"):
                node.load_bundle(path, "worker")
            data = self.bundle()
            del data["certificate_key"]
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "certificate_key"):
                node.load_bundle(path, "master")

    def test_join_version_mismatch_is_rejected(self):
        with patch.object(node, "load_bundle", return_value=self.bundle()):
            with self.assertRaisesRegex(ValueError, "differs"):
                node.validate(self.args("--join-file", "unused", "--version", "1.35.1"))

    def test_interactive_join_uses_same_validation_and_hides_secrets(self):
        args = ["worker", "--node-ip", "192.168.0.202", "--node-name", "worker1", "--join-prompt", "--dry-run"]
        output = io.StringIO()
        with patch.object(node, "prompt_bundle", return_value=self.bundle()) as prompt, redirect_stdout(output):
            self.assertEqual(node.main(args), 0)
        prompt.assert_called_once_with("worker")
        self.assertNotIn(self.bundle()["token"], output.getvalue())

    def test_malformed_interactive_json_has_safe_error(self):
        with patch("builtins.open", unittest.mock.mock_open()), \
                patch.object(node.getpass, "getpass", return_value="sensitive invalid data"):
            with self.assertRaisesRegex(ValueError, "Invalid join JSON") as caught:
                node.prompt_bundle("worker")
        self.assertNotIn("sensitive", str(caught.exception))

    def test_network_overlap_rejected(self):
        for flags in (("--pod-cidr", "10.96.0.0/16"), ("--pod-cidr", "192.168.0.0/24")):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "overlap"):
                node.validate(self.args(*flags))

    def test_dry_run_never_executes_commands_or_preflight(self):
        with patch.object(node, "run") as run, patch.object(node, "preflight") as preflight, redirect_stdout(io.StringIO()):
            self.assertEqual(node.main(["master", "--node-ip", "192.168.0.201", "--node-name", "master1", "--dry-run"]), 0)
            run.assert_not_called()
            preflight.assert_not_called()

    def test_dry_run_never_prints_join_secrets(self):
        args = ["worker", "--node-ip", "192.168.0.202", "--node-name", "worker1", "--join-file", "unused", "--dry-run"]
        output = io.StringIO()
        with patch.object(node, "load_bundle", return_value=self.bundle()), redirect_stdout(output):
            self.assertEqual(node.main(args), 0)
        self.assertNotIn(self.bundle()["token"], output.getvalue())
        self.assertNotIn(self.bundle()["certificate_key"], output.getvalue())

    def test_existing_node_rejected_before_install(self):
        with patch.object(node, "preflight", side_effect=ValueError("Existing node")), patch.object(node, "install") as install:
            self.assertEqual(node.main(["master", "--node-ip", "192.168.0.201", "--node-name", "master1"]), 1)
            install.assert_not_called()

    def test_preflight_detects_existing_kubelet_before_any_command(self):
        with patch.object(node.platform, "system", return_value="Linux"), \
                patch.object(node.platform, "release", return_value="6.8.0"), \
                patch.object(node.os, "geteuid", return_value=0, create=True), \
                patch.object(Path, "read_text", return_value='ID=ubuntu\nVERSION_ID="24.04"\n'), \
                patch.object(Path, "is_dir", return_value=True), \
                patch.object(Path, "exists", side_effect=lambda: True), \
                patch.object(node, "run") as run:
            with self.assertRaisesRegex(ValueError, "Existing/partially configured"):
                node.preflight(self.args())
            run.assert_not_called()

    def test_actual_setup_rejects_wsl_before_any_command(self):
        with patch.object(node.platform, "system", return_value="Linux"), \
                patch.object(node.platform, "release", return_value="6.8-microsoft-standard-WSL2"), \
                patch.object(node.os, "geteuid", return_value=0, create=True), \
                patch.object(node, "run") as run:
            with self.assertRaisesRegex(ValueError, "WSL is not a target VM"):
                node.preflight(self.args())
            run.assert_not_called()

    def test_endpoint_cannot_contain_shell_or_url(self):
        for address in ("https://example:6443", "example;id:6443", "example:0", "example:99999"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                node.endpoint(address)


if __name__ == "__main__":
    unittest.main()
