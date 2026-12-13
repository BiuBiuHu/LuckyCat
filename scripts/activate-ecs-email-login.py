#!/usr/bin/env python3
"""限定现有 ECS 的邮箱登录发布。配置从 stdin 读取，永不打印密钥。"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.request import urlopen


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace(path: Path, data: bytes, mode: int) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".email-release-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--mailer", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0 or not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        raise SystemExit("需要 root 和完整来源 commit")
    root = Path("/opt/luckycat")
    backup = args.backup.resolve()
    if backup.parent != Path("/var/backups/luckycat"):
        raise SystemExit("备份必须位于 LuckyCat 专用目录")
    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["root"] == str(root)
    assert (backup / "luckycat.pgdump").stat().st_size > 0
    assert (backup / "application-before.tgz").stat().st_size > 0
    config = json.load(__import__("sys").stdin)
    expected = {
        "LUCKYCAT_EMAIL_LOGIN", "LUCKYCAT_MAIL_PROVIDER", "EMAIL_SERVICE_BASE_URL",
        "EMAIL_SERVICE_API_KEY", "LUCKYCAT_OWNER_EMAIL", "LUCKYCAT_GUEST_LOGIN",
        "LUCKYCAT_TENANT_STRICT",
    }
    assert set(config) == expected
    assert config["LUCKYCAT_EMAIL_LOGIN"] == "1"
    assert config["LUCKYCAT_MAIL_PROVIDER"] == "email_service"
    assert config["LUCKYCAT_GUEST_LOGIN"] == "0"
    assert config["LUCKYCAT_TENANT_STRICT"] == "1"
    assert config["LUCKYCAT_OWNER_EMAIL"] == "biubiu_hu@qq.com"
    assert config["EMAIL_SERVICE_BASE_URL"] == "https://email-service.anpai.life/api/v1"
    assert config["EMAIL_SERVICE_API_KEY"].startswith("email_")
    assert all(isinstance(v, str) and not any(c in v for c in "\n\r'\\") for v in config.values())
    lock = open(backup / "activation.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for name, digest in manifest["protected"].items():
        assert sha(root / name) == digest, f"发布前文件漂移：{name}"
    mailer = root / "src/luckycat/mailer.py"
    env = root / ".env"
    old_mailer, old_env = mailer.read_bytes(), env.read_bytes()
    updated = old_env.decode()
    for name, value in config.items():
        line = f"{name}='{value}'"
        pattern = rf"(?m)^(?:export\s+)?{re.escape(name)}\s*=.*$"
        if re.search(pattern, updated):
            updated = re.sub(pattern, lambda _: line, updated)
        else:
            updated = updated.rstrip("\n") + "\n" + line + "\n"
    changed = False
    try:
        replace(mailer, args.mailer.read_bytes(), mailer.stat().st_mode & 0o777)
        changed = True
        replace(env, updated.encode(), 0o600)
        subprocess.run(["systemctl", "restart", "luckycat-api"], check=True)
        for attempt in range(30):
            try:
                with urlopen("http://127.0.0.1:8000/api/auth/me", timeout=2) as response:
                    state = json.load(response)
                assert state["auth_required"] and state["methods"] == {"email": True, "password": True, "guest": False}
                break
            except Exception:
                if attempt == 29:
                    raise RuntimeError("发布后登录方式检查失败")
                time.sleep(1)
        assert sha(root / "configs/portfolio.yaml") == manifest["protected"]["configs/portfolio.yaml"]
        assert sha(root / "web/dist/index.html") == manifest["protected"]["web/dist/index.html"]
        for unit, before in manifest["services"].items():
            if unit == "luckycat-api.service":
                continue
            after = subprocess.check_output(["systemctl", "show", unit, "-p", "MainPID", "-p", "ExecMainStartTimestamp", "-p", "ActiveState"], text=True).strip()
            assert before == after, f"其他服务状态变化：{unit}"
        receipt = {"sourceCommit": args.commit, "service": "luckycat-api", "mailerSha256": sha(mailer), "webIndexSha256": sha(root / "web/dist/index.html"), "configKeys": sorted(config), "backup": str(backup), "otherServicesUnchanged": True}
        replace(backup / "activation-receipt.json", json.dumps(receipt, indent=2).encode(), 0o600)
        print(json.dumps(receipt))
    except Exception:
        if changed:
            replace(mailer, old_mailer, 0o644)
            replace(env, old_env, 0o600)
            subprocess.run(["systemctl", "restart", "luckycat-api"], check=True)
        raise


if __name__ == "__main__":
    main()
