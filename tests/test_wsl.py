"""Изоляция WSL-профиля от пользовательского kubeconfig и VM-развёртывания."""

import os
import unittest
from unittest.mock import patch

from infra.wsl import lab as wsl


class WslTests(unittest.TestCase):
    def test_overrides_inherited_vm_kubeconfig_only_for_child_processes(self):
        with patch.dict(os.environ, {"KUBECONFIG": "/home/user/.kube/config-lab"}):
            lab = wsl.Lab()
            self.assertEqual(lab.env["KUBECONFIG"], str(wsl.KUBECONFIG))
            self.assertEqual(os.environ["KUBECONFIG"], "/home/user/.kube/config-lab")

    def test_every_kubernetes_tool_has_explicit_local_context(self):
        lab = wsl.Lab()
        with patch.object(lab, "run") as run:
            lab.kubectl("get", "pods")
            self.assertEqual(run.call_args.args[:5], (
                "kubectl", "--kubeconfig", wsl.KUBECONFIG, "--context", wsl.CONTEXT,
            ))
            lab.helm("list")
            self.assertEqual(run.call_args.args[:5], (
                "helm", "--kubeconfig", wsl.KUBECONFIG, "--kube-context", wsl.CONTEXT,
            ))

    def test_remote_docker_is_rejected(self):
        lab = wsl.Lab()
        lab.env.pop("DOCKER_CONTEXT", None)
        lab.env["DOCKER_HOST"] = "ssh://k8s@192.168.0.201"
        with patch.object(wsl.platform, "system", return_value="Linux"), patch.object(lab, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "локальный Docker"):
                lab.check_docker()
            run.assert_not_called()

    def test_docker_context_takes_precedence_over_host(self):
        lab = wsl.Lab()
        lab.env.update(DOCKER_CONTEXT="remote", DOCKER_HOST="unix:///var/run/docker.sock")
        with patch.object(wsl.platform, "system", return_value="Linux"), patch.object(lab, "run", return_value="ssh://remote"):
            with self.assertRaises(RuntimeError):
                lab.check_docker()

    def test_local_image_is_applied_from_stdin(self):
        lab = wsl.Lab()
        with patch.object(lab, "kubectl", return_value="rendered deployment") as kubectl:
            lab.local_deployment(wsl.ROOT / "k8s/app-deployment.yaml", "myapp", "myapp:wsl-test")
            first = kubectl.call_args_list[0]
            self.assertIn("--local", first.args)
            self.assertIn("myapp=myapp:wsl-test", first.args)
            self.assertEqual(kubectl.call_args.args, ("apply", "-f", "-"))
            self.assertEqual(kubectl.call_args.kwargs["input"], "rendered deployment")

    def test_cluster_export_is_limited_to_wsl_name_and_file(self):
        lab = wsl.Lab()
        with patch.object(lab, "check_docker"), patch.object(wsl.Path, "mkdir"), patch.object(lab, "kubectl"), patch.object(lab, "run", side_effect=[wsl.CLUSTER, ""]) as run:
            lab.select_cluster()
            self.assertEqual(run.call_args.args, (
                "kind", "export", "kubeconfig", "--name", wsl.CLUSTER, "--kubeconfig", wsl.KUBECONFIG,
            ))

    def test_delete_only_targets_named_local_cluster(self):
        lab = wsl.Lab()
        with patch.object(lab, "check_docker"), patch.object(lab, "run") as run:
            lab.delete()
            run.assert_called_once_with(
                "kind", "delete", "cluster", "--name", wsl.CLUSTER, "--kubeconfig", wsl.KUBECONFIG,
            )


if __name__ == "__main__":
    unittest.main()
