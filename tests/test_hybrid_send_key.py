import getpass
import logging
import os
import pathlib
import re
import shutil
import subprocess
from typing import Any

import botocore.exceptions
import pytest

from ssm_tools import hybrid_send_key

requires_posix_shell = pytest.mark.skipif(
    os.name != "posix" or not shutil.which("awk"),
    reason="runs the Linux instance's shell scripts locally",
)

# Shell metacharacters and quotes in the comment must arrive as they are
KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOaH0XUpmyOWrQI3sUdKk5d7V0UQwzkwF2mPZkGr5sNz it\'s $(id) "me"'
USER = getpass.getuser()

# sshd -T shows the conf's AuthorizedKeysCommand if its sshd_config has the Include, else $CURRENT
SSHD = """#!/bin/sh
[ "$1" = -t ] && exit 0
if [ -f "$ROOT/etc/ssh/sshd_config.d/ec2-ssh.conf" ] && [ "$INCLUDE" = yes ]; then
    awk '$1 == "AuthorizedKeysCommand" { $1 = "authorizedkeyscommand"; print }' "$ROOT/etc/ssh/sshd_config.d/ec2-ssh.conf"
else
    echo "authorizedkeyscommand $CURRENT"
fi
"""
SYSTEMCTL = """#!/bin/sh
case $1 in
    cat) printf '%s\\n' "$UNIT" ;;
    -q) [ "$3" = sshd.service ] ;;
    reload) echo "$2" >> "$ROOT/reloaded" ;;
esac
"""
CHCON = """#!/bin/sh
echo "$@" >> "$ROOT/chcon"
"""


class FakeSSM:
    """Runs AWS-RunShellScript here, with its paths under 'root' and stub sshd and systemctl."""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name, script in (("sshd", SSHD), ("systemctl", SYSTEMCTL), ("chcon", CHCON)):
            (bin_dir / name).write_text(script)
            (bin_dir / name).chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "ROOT": str(root),
            "INCLUDE": "yes",
            "CURRENT": "none",
            "UNIT": "ExecStart=/usr/sbin/sshd -D $OPTIONS",
        }
        self.result: subprocess.CompletedProcess = subprocess.CompletedProcess([], 0)

    def send_command(self, **parameters: Any) -> dict[str, Any]:
        assert parameters["DocumentName"] == "AWS-RunShellScript"
        [script] = parameters["Parameters"]["commands"]
        script = re.sub("/etc/ssh/|/usr/local/libexec|/run/|/sys/", lambda match: f"{self.root}{match[0]}", script)
        self.result = subprocess.run(["sh", "-c", script], env=self.env, capture_output=True, text=True, timeout=10)
        return {"Command": {"CommandId": "c-1"}}

    def get_waiter(self, name: str) -> Any:
        assert name == "command_executed"
        return self

    def wait(self, **_kwargs: Any) -> None:
        if self.result.returncode:
            # As the agent puts it
            stderr = f"{self.result.stderr}failed to run commands: exit status {self.result.returncode}"
            response = {"Status": "Failed", "ResponseCode": self.result.returncode, "StandardErrorContent": stderr}
            raise botocore.exceptions.WaiterError("CommandExecuted", "Failed", response)

    def keys(self, user: str = USER) -> str:
        """What sshd gets from the AuthorizedKeysCommand for 'user'"""
        command = self.root / "usr/local/libexec/ec2-ssh-keys"
        return subprocess.run([command, user], capture_output=True, text=True, check=True).stdout


class FakeResolver:
    def __init__(self, ssm_client: FakeSSM, platform: str = "Linux") -> None:
        self.ssm_client = ssm_client
        self.platform = platform

    def platform_type(self, _instance_id: str) -> str:
        return self.platform


@pytest.fixture
def ssm(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> FakeSSM:
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(hybrid_send_key, "offered_keys", lambda config: config["keys"])
    return FakeSSM(tmp_path)


def setup(ssm: FakeSSM) -> None:
    hybrid_send_key.setup(FakeResolver(ssm), "mi-1")


def send_key(ssm: FakeSSM, user: str = USER, keys: tuple[str, ...] = (KEY,), platform: str = "Linux") -> None:
    hybrid_send_key.send_key(FakeResolver(ssm, platform), "mi-1", user, lambda: {"keys": list(keys)})


@requires_posix_shell
def test_setup_then_send(ssm: FakeSSM, caplog: pytest.LogCaptureFixture) -> None:
    setup(ssm)
    command = ssm.root / "usr/local/libexec/ec2-ssh-keys"
    assert command.stat().st_mode & 0o777 == 0o755
    conf = (ssm.root / "etc/ssh/sshd_config.d/ec2-ssh.conf").read_text()
    assert f"AuthorizedKeysCommand {command} %u\nAuthorizedKeysCommandUser nobody\n" in conf
    assert (ssm.root / "reloaded").read_text() == "sshd.service\n"
    assert "Set mi-1 up for SSH keys" in caplog.text

    assert ssm.keys() == ""
    send_key(ssm)
    assert "Sent SSH key SHA256:" in caplog.text
    assert ssm.keys() == f"{KEY}\n"
    assert ssm.keys("someone-else") == ""
    assert (ssm.root / "run/ec2-ssh").stat().st_mode & 0o777 == 0o711
    assert not (ssm.root / "chcon").exists()  # No SELinux
    setup(ssm)  # Again, e.g. for a newer ec2-ssh
    assert ssm.keys() == f"{KEY}\n"


@requires_posix_shell
def test_selinux(ssm: FakeSSM) -> None:
    setup(ssm)
    (ssm.root / "sys/fs/selinux").mkdir(parents=True)
    (ssm.root / "sys/fs/selinux/enforce").write_text("1")
    send_key(ssm)
    assert ssm.keys() == f"{KEY}\n"
    run = ssm.root / "run/ec2-ssh"
    assert (ssm.root / "chcon").read_text() == f"-t ssh_home_t {run} {run}/{USER}\n"


@requires_posix_shell
def test_expired_keys(ssm: FakeSSM, monkeypatch: pytest.MonkeyPatch) -> None:
    setup(ssm)
    monkeypatch.setattr(hybrid_send_key, "KEY_SECONDS", 0)
    send_key(ssm)
    send_key(ssm)
    assert ssm.keys() == ""
    assert len(os.listdir(ssm.root / "run/ec2-ssh" / USER)) == 1  # The other one deleted


@requires_posix_shell
@pytest.mark.parametrize(
    ("variable", "value", "error"),
    [
        ("CURRENT", "/opt/aws/bin/eic_run_authorized_keys %u %f", "AuthorizedKeysCommand: /opt/aws/bin/eic_run"),
        ("UNIT", 'ExecStart=/usr/sbin/sshd -D -o "AuthorizedKeysCommand /x %%u"', "service already has an"),
        ("INCLUDE", "no", "ec2-ssh.conf, does its sshd_config have 'Include "),
    ],
)
def test_setup_refused(ssm: FakeSSM, caplog: pytest.LogCaptureFixture, variable: str, value: str, error: str) -> None:
    ssm.env[variable] = value
    with pytest.raises(SystemExit) as exc:
        setup(ssm)
    assert exc.value.code == 1
    assert "Failed to set mi-1 up for SSH keys: " in caplog.text
    assert error in caplog.text
    assert "failed to run commands" not in caplog.text
    assert not (ssm.root / "etc/ssh/sshd_config.d/ec2-ssh.conf").exists()
    assert not (ssm.root / "reloaded").exists()


@pytest.mark.parametrize(("instance_id", "platform"), [("mi-1", "Windows"), ("i-1", "Linux")])
def test_setup_not_linux_hybrid(
    ssm: FakeSSM,
    caplog: pytest.LogCaptureFixture,
    instance_id: str,
    platform: str,
) -> None:
    with pytest.raises(SystemExit) as exc:
        hybrid_send_key.setup(FakeResolver(ssm, platform), instance_id)
    assert exc.value.code == 1
    assert f"Can't set {instance_id} up for SSH keys, " in caplog.text


@requires_posix_shell
def test_not_set_up(ssm: FakeSSM, caplog: pytest.LogCaptureFixture) -> None:
    send_key(ssm)  # ssh carries on with the keys that are already there
    assert "isn't set up for it. Run 'ec2-ssh --send-key-setup mi-1' once." in caplog.text
    assert not (ssm.root / "run/ec2-ssh").exists()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"platform": "Windows"}, "Not sending an SSH key to mi-1, that only works on Linux, not Windows"),
        ({"keys": ()}, "Not sending an SSH key to mi-1, ssh would use none with a known public key"),
    ],
)
def test_not_sent(
    ssm: FakeSSM,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kwargs: dict[str, Any],
    message: str,
) -> None:
    monkeypatch.setattr(ssm, "send_command", lambda **_: pytest.fail("unexpected SSM SendCommand"))
    send_key(ssm, **kwargs)
    assert message in caplog.text


def test_denied(ssm: FakeSSM, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def denied(**_parameters: Any) -> None:
        error = {"Error": {"Code": "AccessDeniedException", "Message": "not authorized to perform: ssm:SendCommand"}}
        raise botocore.exceptions.ClientError(error, "SendCommand")

    monkeypatch.setattr(ssm, "send_command", denied)
    send_key(ssm)
    assert "WARNING" in caplog.text
    assert "Not sending the SSH key to mi-1: not authorized to perform: ssm:SendCommand" in caplog.text


@requires_posix_shell
@pytest.mark.parametrize("user", ["no-such-user-ec2ssh", "../../etc"])
def test_no_such_user(ssm: FakeSSM, caplog: pytest.LogCaptureFixture, user: str) -> None:
    setup(ssm)
    with pytest.raises(SystemExit) as exc:
        send_key(ssm, user)
    assert exc.value.code == 1
    assert "Failed to send the SSH key to mi-1: " in caplog.text
    assert os.listdir(ssm.root / "run") == ["sshd"]
