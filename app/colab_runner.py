from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import keyring

from .config import AppStore, EventBus, PROFILES_DIR

COLAB_KEYRING_SERVICE = "google-colab-cli"
COLAB_KEYRING_USER = "oauth_token"
STUDIO_KEYRING_SERVICE = "colab-gpu-studio-profiles"

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "")


@dataclass
class CmdResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_sec: float = 0.0

    @property
    def combined(self) -> str:
        parts = [p.strip() for p in (self.stdout, self.stderr) if p and p.strip()]
        return "\n".join(parts)


class ColabRunner:
    """Hardened wrapper around `colab.exe` with:
    - Closed stdin (never hangs on interactive OAuth fallback)
    - Hard timeout + full Windows process tree kill (`taskkill /T /F`)
    - UTF-8 no-BOM LF temporary script launcher
    - Multi-account profile switching (Keyring OAuth slots + isolated `--config` or ADC credentials)
    """

    def __init__(self, store: AppStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self._oauth_lock = threading.RLock()
        self._login_pause_event = threading.Event()
        self._login_account_id: Optional[str] = None
        self._prev_profile_before_login: Optional[str] = None
        self._current_keyring_profile: Optional[str] = None
        self._default_proxy_resolver: Optional[Callable[[str], Optional[str]]] = None
        self._init_default_keyring_snapshot()

    def set_default_proxy_resolver(self, resolver: Callable[[str], Optional[str]]) -> None:
        self._default_proxy_resolver = resolver

    def is_login_in_progress(self) -> bool:
        return self._login_pause_event.is_set()

    def login_status(self) -> Dict[str, Any]:
        return {
            "in_progress": self._login_pause_event.is_set(),
            "account_id": self._login_account_id,
        }

    def _init_default_keyring_snapshot(self) -> None:
        """Detect which saved account actually owns the active Windows Keyring slot using refresh_token fingerprint.
        NEVER blindly assume the active slot belongs to 'default' (prevents cross-account overwrite on restart!)."""
        try:
            cur = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
            cur_fp = self._token_fingerprint(cur)
            matched_id: Optional[str] = None
            if cur_fp:
                for acc in self.store.list_accounts():
                    aid = acc["id"]
                    if acc.get("auth_mode") != "oauth2":
                        continue
                    saved = keyring.get_password(STUDIO_KEYRING_SERVICE, aid)
                    if saved and self._token_fingerprint(saved) == cur_fp:
                        matched_id = aid
                        break

            if matched_id:
                self._current_keyring_profile = matched_id
            elif cur:
                # Active token does not match any saved profile yet; only snapshot into 'default' if 'default' is empty!
                default_saved = keyring.get_password(STUDIO_KEYRING_SERVICE, "default")
                if not default_saved:
                    keyring.set_password(STUDIO_KEYRING_SERVICE, "default", cur)
                    self._current_keyring_profile = "default"
                else:
                    self._current_keyring_profile = None
            else:
                self._current_keyring_profile = None
        except Exception:
            self._current_keyring_profile = None

    def has_saved_token(self, account_id: str) -> bool:
        acc = self.store.get_account(account_id)
        if acc.get("auth_mode") == "adc":
            p = acc.get("adc_credentials_path", "")
            return bool(p and os.path.isfile(p))
        try:
            return bool(keyring.get_password(STUDIO_KEYRING_SERVICE, account_id))
        except Exception:
            return False

    @staticmethod
    def _token_fingerprint(token_json_str: Optional[str]) -> str:
        """Stable SHA-256 fingerprint of the OAuth refresh_token (or whole JSON) to detect duplicate slots offline."""
        if not token_json_str:
            return ""
        try:
            import hashlib, json
            data = json.loads(token_json_str)
            core = data.get("refresh_token") or data.get("token") or token_json_str
            return hashlib.sha256(str(core).encode("utf-8")).hexdigest()[:16]
        except Exception:
            import hashlib
            return hashlib.sha256(token_json_str.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _extract_token_email(token_json_str: Optional[str]) -> str:
        """Decode real Google email from OAuth2 token JSON (id_token JWT or userinfo API via httpx), never logging secrets."""
        if not token_json_str:
            return ""
        try:
            import base64, json, httpx
            data = json.loads(token_json_str)
            if data.get("account") and "@" in str(data["account"]):
                return str(data["account"]).strip().lower()
            id_tok = data.get("id_token") or ""
            if id_tok and id_tok.count(".") == 2:
                payload_b64 = id_tok.split(".")[1]
                payload_b64 += "=" * (-len(payload_b64) % 4)
                claims = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8", errors="ignore"))
                if claims.get("email"):
                    return str(claims["email"]).strip().lower()
            access_tok = data.get("token") or data.get("access_token") or ""
            if access_tok:
                r = httpx.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_tok}"},
                    timeout=8.0,
                )
                if r.status_code == 200:
                    info = r.json()
                    if info.get("email"):
                        return str(info["email"]).strip().lower()
        except Exception:
            pass
        return ""

    def get_slot_real_email(self, account_id: str) -> str:
        acc = self.store.get_account(account_id)
        if acc.get("auth_mode") == "adc":
            return acc.get("email", "")
        try:
            tok = keyring.get_password(STUDIO_KEYRING_SERVICE, account_id)
            if not tok and account_id == "default":
                tok = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
            return self._extract_token_email(tok)
        except Exception:
            return ""

    def _find_duplicate_owner(self, account_id: str, email: str, token_fp: str) -> Optional[str]:
        for other in self.store.list_accounts():
            oid = other["id"]
            if oid == account_id:
                continue
            if email:
                other_email = other.get("verified_email") or self.get_slot_real_email(oid)
                if other_email and other_email.lower() == email.lower():
                    return other.get("name", oid)
            if token_fp:
                other_tok = keyring.get_password(STUDIO_KEYRING_SERVICE, oid)
                if other_tok and self._token_fingerprint(other_tok) == token_fp:
                    return other.get("name", oid)
        return None

    def capture_current_keyring_to_profile(self, account_id: str) -> Dict[str, Any]:
        """Save current google-colab-cli keyring token into profile slot and verify uniqueness."""
        with self._oauth_lock:
            tok = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
            if not tok:
                return {"ok": False, "error": "未在系统凭据库中检测到当前 OAuth Token，请先完成登录。"}
            real_email = self._extract_token_email(tok)
            fp = self._token_fingerprint(tok)
            dup_owner = self._find_duplicate_owner(account_id, real_email, fp)
            if dup_owner:
                who = real_email or f"指纹 {fp[:8]}"
                return {
                    "ok": False,
                    "duplicate": True,
                    "real_email": real_email,
                    "error": f"当前登录凭证 ({who}) 与已有账号 [{dup_owner}] 完全相同！请点「一键安全登录」并用无痕窗口切换到另一个 Google 账号登录。",
                }
            keyring.set_password(STUDIO_KEYRING_SERVICE, account_id, tok)
            self._current_keyring_profile = account_id
            if real_email:
                acc = self.store.get_account(account_id)
                self.store.upsert_account({**acc, "verified_email": real_email, "email": acc.get("email") or real_email})
            return {"ok": True, "real_email": real_email}

    def finish_interactive_login(self, account_id: str, success: bool = True) -> Dict[str, Any]:
        """Auto-capture fresh OAuth token after interactive terminal login and resume background tasks."""
        captured = False
        real_email = ""
        dup_owner = None
        with self._oauth_lock:
            if success:
                tok = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
                if tok:
                    real_email = self._extract_token_email(tok)
                    fp = self._token_fingerprint(tok)
                    dup_owner = self._find_duplicate_owner(account_id, real_email, fp)
                    if not dup_owner:
                        keyring.set_password(STUDIO_KEYRING_SERVICE, account_id, tok)
                        self._current_keyring_profile = account_id
                        captured = True
                        if real_email:
                            acc_cur = self.store.get_account(account_id)
                            self.store.upsert_account({**acc_cur, "verified_email": real_email, "email": real_email})
            # Restore previous profile if login was cancelled/failed or duplicate
            if not captured and self._prev_profile_before_login:
                prev_tok = keyring.get_password(STUDIO_KEYRING_SERVICE, self._prev_profile_before_login)
                if prev_tok:
                    keyring.set_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER, prev_tok)
                    self._current_keyring_profile = self._prev_profile_before_login
            self._login_account_id = None
            self._login_pause_event.clear()

        acc = self.store.get_account(account_id)
        if captured:
            self.bus.emit("account", f"🎉 账号 [{acc.get('name', account_id)}] 已绑定真实 Google 账号 ({real_email or '已验证'})！后台保活已恢复。", level="success")
        elif dup_owner:
            self.bus.emit("account", f"⚠️ 登录被拦截：刚授权的 Google 账号 ({real_email}) 与 [{dup_owner}] 重复！请在浏览器选择另一个账号重新授权。", level="error")
        else:
            self.bus.emit("account", f"账号 [{acc.get('name', account_id)}] 登录窗口已关闭（未检测到新凭证），已恢复原凭证与后台保活。", level="warn")
        self.bus.notify("login_status", self.login_status())
        return {"ok": captured, "captured": captured, "real_email": real_email, "duplicate_of": dup_owner, "account_id": account_id}

    def launch_interactive_login_terminal(self, account_id: str) -> Dict[str, Any]:
        """Open a visible Windows terminal for standard Colab OAuth login with automatic keyring backup, pause lock & auto-capture."""
        acc = self.store.get_account(account_id)
        cfg = self.store.get_config()
        colab_exe = cfg.get("colab_exe", "colab.exe")
        ui_port = int(cfg.get("ui_port", 18765))
        cfg_flag = ""
        cfg_path = self._resolve_config_path(acc)
        if cfg_path:
            cfg_flag = f'--config "{cfg_path}"'

        with self._oauth_lock:
            cur = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
            prev_prof = self._current_keyring_profile or "default"
            if cur:
                try:
                    keyring.set_password(STUDIO_KEYRING_SERVICE, prev_prof, cur)
                except Exception:
                    pass
            self._prev_profile_before_login = prev_prof
            self._login_account_id = account_id
            self._login_pause_event.set()

        self.bus.notify("login_status", self.login_status())

        # Write PowerShell helper as UTF-8 WITH BOM (utf-8-sig) so Windows PowerShell 5.1 parses Chinese cleanly!
        login_ps = Path(tempfile.gettempdir()) / f"colab_studio_login_{account_id}.ps1"
        acc_name = acc.get("name", account_id).replace('"', "'").replace("`", "")
        cfg_ps_args = f'@("--config", "{cfg_path}")' if cfg_path else '@()'
        script_text = f'''$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$cfgArgs = {cfg_ps_args}
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Colab GPU Studio - Multi-Account OAuth Login: [{acc_name}]" -ForegroundColor Cyan
Write-Host "  (Background keepalive is safely paused while you log in)" -ForegroundColor DarkGray
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""
& "{colab_exe}" @cfgArgs logout
Write-Host ""
Write-Host ">>> 请复制下方链接在浏览器（建议无痕窗口）登录【{acc_name}】，把授权码粘回这里回车：" -ForegroundColor Yellow
Write-Host ""
& "{colab_exe}" @cfgArgs usage
$ok = ($LASTEXITCODE -eq 0)
if ($ok) {{
    Write-Host ""
    Write-Host ">>> 授权成功！正在核验 Google 邮箱并归档进槽位 [{acc_name}]..." -ForegroundColor Green
    try {{
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:{ui_port}/api/accounts/{account_id}/login-complete?success=true" -Method Post -TimeoutSec 25
        if ($resp.captured) {{
            Write-Host ">>> 绑定成功！真实账号: $($resp.real_email) - 本窗口 3 秒后自动关闭。" -ForegroundColor Green
            Start-Sleep -Seconds 3
        }} else {{
            Write-Host ">>> 警告：刚授权的邮箱 ($($resp.real_email)) 与已有账号 [$($resp.duplicate_of)] 重复！请用无痕窗口切换另一个 Google 账号重试。" -ForegroundColor Red
            Read-Host "按回车关闭窗口"
        }}
    }} catch {{
        Write-Host ">>> 回调应用失败: $($_.Exception.Message)" -ForegroundColor Yellow
        Read-Host "按回车关闭窗口"
    }}
}} else {{
    Write-Host ""
    Write-Host ">>> 登录未完成，正在恢复原账号凭证与后台保活..." -ForegroundColor Yellow
    try {{
        Invoke-RestMethod -Uri "http://127.0.0.1:{ui_port}/api/accounts/{account_id}/login-complete?success=false" -Method Post -TimeoutSec 10 | Out-Null
    }} catch {{}}
    Read-Host "按回车关闭窗口"
}}
'''
        login_ps.write_text(script_text, encoding="utf-8-sig")

        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(login_ps)],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

        # Safety watchdog: if user closes the terminal window directly via X button, still release the pause lock!
        def _watch_terminal() -> None:
            proc.wait()
            time.sleep(0.5)
            if self._login_pause_event.is_set() and self._login_account_id == account_id:
                self.finish_interactive_login(account_id, success=False)
            try:
                if login_ps.exists():
                    login_ps.unlink()
            except Exception:
                pass

        threading.Thread(target=_watch_terminal, daemon=True, name=f"login-watch-{account_id}").start()
        self.bus.emit("account", f"已打开 [{acc.get('name', account_id)}] 独立安全登录终端（后台心跳已自动暂停，登录完成后将自动捕获凭证）。")
        return {"ok": True, "message": "已打开安全登录终端！登录完成后会自动保存凭证并恢复保活，无需手动再点保存。"}

    def _activate_oauth_slot_locked(self, account: Dict[str, Any]) -> None:
        aid = account["id"]
        if account.get("auth_mode") != "oauth2":
            return
        try:
            cur_tok = keyring.get_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER)
            target_tok = keyring.get_password(STUDIO_KEYRING_SERVICE, aid)
            cur_fp = self._token_fingerprint(cur_tok)
            target_fp = self._token_fingerprint(target_tok)

            # Fast path ONLY if active keyring actually matches target account's refresh_token fingerprint!
            if self._current_keyring_profile == aid and target_fp and cur_fp == target_fp:
                return

            # Before swapping out, ONLY save cur_tok back to its owner slot if its refresh_token fingerprint MATCHES!
            # (Refreshing access_token keeps identical refresh_token; cross-account tokens have different fingerprints.)
            if cur_tok and cur_fp:
                owner_id = self._current_keyring_profile
                if owner_id:
                    owner_saved = keyring.get_password(STUDIO_KEYRING_SERVICE, owner_id)
                    if owner_saved and self._token_fingerprint(owner_saved) == cur_fp:
                        keyring.set_password(STUDIO_KEYRING_SERVICE, owner_id, cur_tok)
                else:
                    # Try matching by fingerprint across all known accounts
                    for acc_item in self.store.list_accounts():
                        oid = acc_item["id"]
                        osaved = keyring.get_password(STUDIO_KEYRING_SERVICE, oid)
                        if osaved and self._token_fingerprint(osaved) == cur_fp:
                            keyring.set_password(STUDIO_KEYRING_SERVICE, oid, cur_tok)
                            break

            if target_tok:
                keyring.set_password(COLAB_KEYRING_SERVICE, COLAB_KEYRING_USER, target_tok)
                self._current_keyring_profile = aid
            else:
                self._current_keyring_profile = None
                self.bus.emit("account", f"账号 [{account.get('name', aid)}] 尚未绑定独立 OAuth 凭证，请先点击「一键安全登录」。", level="warn")
        except Exception as exc:
            self.bus.emit("account", f"切换账号 Keyring 槽位时警告: {exc}", level="warn")

    def _resolve_config_path(self, account: Dict[str, Any]) -> str:
        aid = account["id"]
        if aid == "default" and not account.get("config_path"):
            return ""
        p = account.get("config_path") or str(PROFILES_DIR / aid / "sessions.json")
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        return p

    def _build_env_and_args(
        self,
        account: Dict[str, Any],
        cli_args: List[str],
        req_timeout_sec: int = 55,
        assign_retries: int = 0,
        proxy_url: Optional[str] = None,
    ) -> tuple[List[str], Dict[str, str]]:
        cfg = self.store.get_config()
        colab_exe = cfg.get("colab_exe") or "colab.exe"
        prefix: List[str] = [colab_exe]

        cfg_path = self._resolve_config_path(account)
        if cfg_path:
            prefix.extend(["--config", cfg_path])
        if account.get("use_public_api"):
            prefix.append("--public-api")
        if account.get("auth_mode") == "adc":
            prefix.extend(["--auth", "adc"])

        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["COLAB_CLI_ASSIGN_RETRIES"] = str(assign_retries)
        env["COLAB_CLI_REQUEST_TIMEOUT"] = str(req_timeout_sec)
        local_bin = str(Path.home() / ".local" / "bin")
        if local_bin not in env.get("PATH", ""):
            env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
        if account.get("auth_mode") == "adc" and account.get("adc_credentials_path"):
            env["GOOGLE_APPLICATION_CREDENTIALS"] = account["adc_credentials_path"]

        effective_proxy = proxy_url
        if effective_proxy is None and self._default_proxy_resolver:
            try:
                effective_proxy = self._default_proxy_resolver(account["id"])
            except Exception:
                effective_proxy = None
        if effective_proxy:
            env["HTTP_PROXY"] = effective_proxy
            env["HTTPS_PROXY"] = effective_proxy
            env["http_proxy"] = effective_proxy
            env["https_proxy"] = effective_proxy
            env["NO_PROXY"] = "127.0.0.1,localhost"
        return prefix + cli_args, env

    @staticmethod
    def _kill_tree(pid: int) -> None:
        try:
            subprocess.run(
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
            )
        except Exception:
            pass

    def run(
        self,
        cli_args: List[str],
        account_id: Optional[str] = None,
        hard_timeout_sec: int = 65,
        req_timeout_sec: int = 55,
        assign_retries: int = 0,
        proxy_url: Optional[str] = None,
    ) -> CmdResult:
        account = self.store.get_account(account_id)
        use_lock = account.get("auth_mode", "oauth2") == "oauth2"
        if use_lock and self._login_pause_event.is_set():
            return CmdResult(
                exit_code=75,
                stdout="",
                stderr="正在进行多账号 OAuth 登录授权，后台命令已自动暂缓以防串号。",
                timed_out=False,
                duration_sec=0.0,
            )
        ctx = self._oauth_lock if use_lock else _NullContext()

        with ctx:
            if use_lock:
                self._activate_oauth_slot_locked(account)
            cmd, env = self._build_env_and_args(account, cli_args, req_timeout_sec, assign_retries, proxy_url=proxy_url)
            t0 = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                out_b, err_b = proc.communicate(timeout=hard_timeout_sec)
                dt = time.monotonic() - t0
                return CmdResult(
                    exit_code=proc.returncode,
                    stdout=strip_ansi(out_b.decode("utf-8", errors="replace")),
                    stderr=strip_ansi(err_b.decode("utf-8", errors="replace")),
                    timed_out=False,
                    duration_sec=dt,
                )
            except subprocess.TimeoutExpired:
                self._kill_tree(proc.pid)
                try:
                    out_b, err_b = proc.communicate(timeout=3)
                except Exception:
                    out_b, err_b = b"", b""
                dt = time.monotonic() - t0
                return CmdResult(
                    exit_code=124,
                    stdout=strip_ansi(out_b.decode("utf-8", errors="replace")),
                    stderr=strip_ansi(err_b.decode("utf-8", errors="replace")) + f"\n[HARD_TIMEOUT after {hard_timeout_sec}s]",
                    timed_out=True,
                    duration_sec=dt,
                )

    def run_streaming(
        self,
        cli_args: List[str],
        on_line: Callable[[str], None],
        account_id: Optional[str] = None,
        hard_timeout_sec: int = 1200,
        cancel_event: Optional[threading.Event] = None,
    ) -> CmdResult:
        """Stream line-by-line stdout/stderr for long-running remote deployments."""
        account = self.store.get_account(account_id)
        with self._oauth_lock:
            if account.get("auth_mode", "oauth2") == "oauth2":
                self._activate_oauth_slot_locked(account)
            cmd, env = self._build_env_and_args(account, cli_args, req_timeout_sec=120, assign_retries=0)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

        t0 = time.monotonic()
        collected: List[str] = []
        timed_out = False

        def reader() -> None:
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                line = strip_ansi(raw.decode("utf-8", errors="replace")).rstrip("\r\n")
                if line:
                    collected.append(line)
                    try:
                        on_line(line)
                    except Exception:
                        pass

        t = threading.Thread(target=reader, daemon=True)
        t.start()

        while proc.poll() is None:
            if cancel_event and cancel_event.is_set():
                self._kill_tree(proc.pid)
                on_line("[CANCELLED] 用户手动中止了任务。")
                break
            if time.monotonic() - t0 > hard_timeout_sec:
                timed_out = True
                self._kill_tree(proc.pid)
                on_line(f"[TIMEOUT] 超过 {hard_timeout_sec}s 硬超时，已终止。")
                break
            time.sleep(0.25)

        t.join(timeout=3)
        code = 124 if timed_out else (proc.returncode if proc.returncode is not None else 1)
        return CmdResult(
            exit_code=code,
            stdout="\n".join(collected),
            stderr="",
            timed_out=timed_out,
            duration_sec=time.monotonic() - t0,
        )

    def exec_python(
        self,
        session_name: str,
        python_code: str,
        account_id: Optional[str] = None,
        exec_timeout_sec: int = 45,
        hard_timeout_sec: int = 60,
    ) -> CmdResult:
        """Write UTF-8 no-BOM LF Python script to temp file and run via `colab exec -f`."""
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                suffix=".py",
                prefix="colab_studio_",
                delete=False,
            ) as f:
                f.write(python_code)
                tmp_path = f.name
            return self.run(
                ["exec", "-s", session_name, "--timeout", str(exec_timeout_sec), "-f", tmp_path],
                account_id=account_id,
                hard_timeout_sec=hard_timeout_sec,
                req_timeout_sec=exec_timeout_sec + 10,
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def exec_python_streaming(
        self,
        session_name: str,
        python_code: str,
        on_line: Callable[[str], None],
        account_id: Optional[str] = None,
        exec_timeout_sec: int = 1200,
        cancel_event: Optional[threading.Event] = None,
    ) -> CmdResult:
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                suffix=".py",
                prefix="colab_deploy_",
                delete=False,
            ) as f:
                f.write(python_code)
                tmp_path = f.name
            return self.run_streaming(
                ["exec", "-s", session_name, "--timeout", str(exec_timeout_sec), "-f", tmp_path],
                on_line=on_line,
                account_id=account_id,
                hard_timeout_sec=exec_timeout_sec + 60,
                cancel_event=cancel_event,
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass


class _NullContext:
    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False
