"""Проверки оркестрации без обращения к Docker и кластеру."""

import unittest
from unittest.mock import patch

import launcher


class LauncherTests(unittest.TestCase):
    def test_command_failure_is_not_success(self):
        with patch.object(launcher, "run_command", return_value=(False, "", "unavailable")):
            self.assertEqual(launcher.main(["--start"]), 1)

    def test_deploy_stops_on_apply_failure(self):
        with patch.object(launcher, "run_command", return_value=(False, "", "invalid manifest")) as run:
            with self.assertRaises(RuntimeError):
                launcher.deploy_app()
            self.assertEqual(run.call_count, 1)

    def test_failed_rollout_is_failure(self):
        with patch.object(launcher, "run_command", side_effect=[
            (True, "", ""), (True, "", ""), (True, "", ""),
            (True, "", ""), (False, "", "timeout"),
        ]):
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                launcher.deploy_app()

    def test_client_uses_repository_compose_file(self):
        with patch.object(launcher, "run_command", return_value=(True, "", "")) as run:
            launcher.start_client()
            self.assertEqual(run.call_args.args[0], [
                "docker", "compose", "-p", "k8s-lab", "-f",
                str(launcher.ROOT / "docker-compose.yml"), "up", "-d", "--build",
            ])

    def test_compose_legacy_fallback(self):
        with patch.object(launcher, "run_command", side_effect=[(False, "", ""), (True, "", "")]):
            self.assertEqual(launcher.compose_command("down")[0], "docker-compose")

    def test_partial_cleanup_removes_podmonitor(self):
        with patch.object(launcher, "stop_client"), patch.object(launcher, "require_command") as run:
            launcher.clean_partial()
            commands = [call.args[0] for call in run.call_args_list]
            self.assertTrue(any(str(launcher.ROOT / "k8s/podmonitor.yaml") in cmd for cmd in commands))
            self.assertFalse(any("namespace" in cmd or "helm" in cmd for cmd in commands))

    def test_failed_helm_release_is_not_ready(self):
        with patch.object(launcher, "require_command", return_value='[{"name":"monitoring","status":"failed"}]'):
            with self.assertRaises(RuntimeError):
                launcher.install_monitoring()

    def test_argo_owned_resources_are_not_mutated(self):
        with patch.object(launcher, "require_command", side_effect=["applications.argoproj.io\n", '{"metadata":{"name":"myapp"}}']):
            with self.assertRaisesRegex(RuntimeError, "Argo CD"):
                launcher.check_manual_ownership()

    def test_client_mode_does_not_access_cluster(self):
        with patch.object(launcher, "require_command"), patch.object(launcher, "start_client") as start, patch.object(launcher, "check_kubernetes") as check:
            self.assertEqual(launcher.main(["--client-start"]), 0)
            start.assert_called_once()
            check.assert_not_called()

    def test_redis_must_be_ready_before_api_deploy(self):
        with patch.object(launcher, "run_command", side_effect=[
            (True, "", ""), (False, "", "PVC Pending"),
        ]) as run:
            with self.assertRaisesRegex(RuntimeError, "PVC Pending"):
                launcher.deploy_app()
            self.assertEqual(run.call_count, 2)

    def test_kubesphere_is_independent_of_docker_and_app_ownership(self):
        with patch.object(launcher, "check_kubernetes"), patch.object(launcher, "install_kubesphere") as install, patch.object(launcher, "require_command") as run:
            self.assertEqual(launcher.main(["--kubesphere-install"]), 0)
            install.assert_called_once()
            run.assert_not_called()

    def test_kubesphere_uses_local_pinned_chart_and_values(self):
        with patch.object(launcher, "require_command", side_effect=[
            '{"serverVersion":{"major":"1","minor":"36"}}', '',
        ]) as run:
            launcher.install_kubesphere()
            command = run.call_args.args[0]
            self.assertIn(str(launcher.ROOT / "infra/kubesphere/vendor/ks-core-1.1.5.tgz"), command)
            self.assertIn(str(launcher.ROOT / "infra/kubesphere/values.yaml"), command)
            self.assertIn("--wait", command)


if __name__ == "__main__":
    unittest.main()
