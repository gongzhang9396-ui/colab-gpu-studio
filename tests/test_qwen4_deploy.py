import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from app.api import StudioCore
from app.deploy_engine import DeployEngine, build_qwen4_pro_bash, build_qwen4_strata_dflash2_bash
from app.qwen4 import build_basalt_bash


def bash_path():
    if os.name == "nt" and shutil.which("git"):
        path = Path(shutil.which("git")).parents[1] / "bin" / "bash.exe"
        if path.is_file():
            return str(path)
    return shutil.which("bash")


class Qwen4DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.engine = DeployEngine(Mock(), Mock(), Mock(), Mock())
        self.engine.store.get_account.return_value = {"id": "acc"}

    def test_ui_and_remote_auto_tiers(self):
        presets = {p["id"]: p for p in self.engine.presets()}
        tiers = presets["qwen4_strata_dflash2"]["tiers"]
        script = build_qwen4_strata_dflash2_bash({})
        plan = script.split("<<'PLAN'\n")[1].split("\nPLAN\n")[0]
        for mb, pack, ctx, vision in (
            (97887, "UD-Q6_K_XL", "1m", "on"),
            (81000, "UD-Q6_K_XL", "1m", "on"),
            (40536, "UD-Q4_K_XL", "1m", "cpu"),
            (23034, "GSQ-RCO-IQ3_XXS", "128k", "off"),
        ):
            tier = next(t for t in tiers if mb >= t["min_mb"])
            self.assertEqual(tier["pack"], pack)
            output = io.StringIO()
            with patch.object(sys, "argv", ["-", str(mb), "auto", "auto", "auto", "auto"]), contextlib.redirect_stdout(output):
                exec(plan, {})
            location = "gpu" if mb == 97887 else "auto"
            self.assertEqual(output.getvalue().split(), [pack, ctx, "int8", vision, location])
            self.assertEqual(tier["kv_location"], location)
        with patch.object(sys, "argv", ["-", "40536", "UD-Q6_K_XL", "1m", "auto", "off"]), contextlib.redirect_stdout(io.StringIO()):
            cfg = {}
            exec(plan, cfg)
        self.assertEqual(cfg["kv"], "q4_0")

    def test_auto_blackwell_only_and_duplicate_jobs(self):
        core = Mock()
        core.store.get_config.return_value = {}
        core.deploy.start_deploy.return_value = {"ok": True}
        for name, preset in (("RTX PRO 6000 Blackwell", "qwen4_basalt"), ("H100", "qwen4_strata_dflash2")):
            core.store.get_session_meta.return_value = {"gpu_name": name, "vram_total_mb": 97887}
            StudioCore._on_auto_deploy(core, "acc", "vm", "qwen4_basalt")
            self.assertEqual(core.deploy.start_deploy.call_args.args, ("vm", preset))
        with patch("app.deploy_engine.threading.Thread") as thread:
            self.assertFalse(self.engine.start_deploy("vm", "qwen4_strata_dflash2", params={"pack": "bad"})["ok"])
            self.assertTrue(self.engine.start_deploy("vm", "qwen4_basalt")["ok"])
            self.assertFalse(self.engine.start_deploy("vm", "qwen4_pro")["ok"])
            thread.return_value.start.assert_called_once()

    @unittest.skipUnless(bash_path(), "Bash required")
    def test_rendered_shell_and_fallback_bounds(self):
        for builder in (build_qwen4_pro_bash, build_qwen4_strata_dflash2_bash, build_basalt_bash):
            script = builder({"api_key": "k ' $foo #", "enable_mtp": False})
            self.assertIn("SC117/", script)
            self.assertNotIn("__QWEN_", script)
            self.assertNotIn("print(json.dumps(info", script)
            self.assertLess(script.index("dl_file "), script.index("endpoint_info.json"))
            subprocess.run([bash_path(), "-n"], input=script.encode(), check=True)
        script = build_qwen4_strata_dflash2_bash({})
        ladder = script[script.index("ctx_k()"):script.index("# Warm the host-side")]
        for ctx, draft in (("128k", "off"), ("32k", "off"), ("1m", "dflash2")):
            setup = f"CTX_ARG={ctx}; DRAFTING_CHOICE={draft}; KV_MODE=q4_0; VISION_MODE=off\n"
            setup += 'try_strata_launch() { echo "$@"; return 1; }\n'
            result = subprocess.run([bash_path()], input=(setup + ladder).encode(), capture_output=True)
            self.assertEqual(result.returncode, 1)
            runs = result.stdout.decode().splitlines()[:-1]
            self.assertEqual(len(runs), len(set(runs)))
            if draft == "off":
                self.assertTrue(all(line.startswith("off ") for line in runs))
                self.assertNotIn("512k", " ".join(runs))
            self.assertEqual(runs[-1], "off 32k q4_0 off")
