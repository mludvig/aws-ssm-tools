# Send SSH keys to Linux hybrid instances (mi-...), which EC2 Instance Connect doesn't serve.
#
# 'ec2-ssh --send-key-setup' sets sshd up once with an AuthorizedKeysCommand that reads the keys
# in /run/ec2-ssh/USER/, and each connection writes its key there with SSM Run Command, for 60 s.
# See docs/adr/0028-hybrid-send-key.md

import logging
import re
import secrets
import shlex
import sys
from collections.abc import Callable
from typing import Any

import botocore.exceptions

from .ec2_instance_connect import fingerprint, offered_keys
from .resolver import InstanceResolver

logger = logging.getLogger("ssm-tools.hybrid-send-key")

KEY_SECONDS = 60  # As long as EC2 Instance Connect keeps a key
NOT_SET_UP = 3  # The push script's exit code without the setup

# Run by sshd as nobody, for each login: print the keys for user $1 that haven't expired
KEYS_COMMAND = r"""#!/bin/sh
# Installed by ec2-ssh --send-key-setup. Prints the unexpired SSH keys that ec2-ssh sent for user $1.
now=$(date +%s)
for key in "/run/ec2-ssh/$1"/*; do
    expiry=${key##*/}
    [ "${expiry%%-*}" -gt "$now" ] 2>/dev/null && cat "$key"
done
exit 0
"""

# As root. Refuses another AuthorizedKeysCommand: sshd only runs one.
SETUP_SCRIPT = rf"""set -e
umask 022
conf=/etc/ssh/sshd_config.d/ec2-ssh.conf
command=/usr/local/libexec/ec2-ssh-keys
mkdir -p /run/sshd  # sshd -T needs it, and a socket-activated sshd may not have made it yet
config=$(sshd -T)
current=$(echo "$config" | awk '$1 == "authorizedkeyscommand" {{ $1 = ""; print substr($0, 2) }}')
if [ "$current" != none ] && [ "$current" != "$command %u" ]; then
    echo "sshd already has an AuthorizedKeysCommand: $current" >&2
    exit 1
fi
# E.g. Ubuntu's EC2 Instance Connect sets it with sshd -o, which beats the config files
if systemctl cat ssh.service sshd.service 2>/dev/null | grep -i '^ExecStart=.*AuthorizedKeysCommand' >&2; then
    echo "sshd's service already has an AuthorizedKeysCommand" >&2
    exit 1
fi
mkdir -p /usr/local/libexec /etc/ssh/sshd_config.d
cat > "$command.tmp" << 'EOF'
{KEYS_COMMAND}EOF
chmod 755 "$command.tmp"
mv "$command.tmp" "$command"
cat > "$conf" << EOF
# Added by ec2-ssh --send-key-setup, for the SSH keys that it sends with SSM Run Command
AuthorizedKeysCommand $command %u
AuthorizedKeysCommandUser nobody
EOF
if ! sshd -t || ! sshd -T | grep -qxF "authorizedkeyscommand $command %u"; then
    rm -f "$conf"
    echo "sshd doesn't use $conf, does its sshd_config have 'Include /etc/ssh/sshd_config.d/*.conf'?" >&2
    exit 1
fi
if systemctl -q is-active sshd.service; then
    systemctl reload sshd.service
elif systemctl -q is-active ssh.service; then
    systemctl reload ssh.service
fi
"""

# As root, after the variables user, key, name and seconds. /run is cleared on reboot.
PUSH_SCRIPT = rf"""set -e
umask 022
[ -f /etc/ssh/sshd_config.d/ec2-ssh.conf ] || exit {NOT_SET_UP}
id -u -- "$user" > /dev/null
dir=/run/ec2-ssh/$user
mkdir -p -m 711 /run/ec2-ssh
mkdir -p "$dir"
# SELinux lets sshd read only some types, e.g. authorized_keys' ssh_home_t, which the files inherit from $dir
if [ -e /sys/fs/selinux/enforce ]; then
    chcon -t ssh_home_t /run/ec2-ssh "$dir"
fi
now=$(date +%s)
for old in "$dir"/*; do
    expiry=${{old##*/}}
    [ "${{expiry%%-*}}" -gt "$now" ] 2>/dev/null || rm -f "$old"
done
printf '%s\n' "$key" > "$dir/.$name"
mv "$dir/.$name" "$dir/$((now + seconds))-$name"
"""


def run_script(ssm_client: Any, instance_id: str, script: str) -> tuple[int, str]:
    """Run the shell script as root on the instance with SSM Run Command. Return its exit code and error."""
    logger.debug("Running on %s with SSM Run Command: %s", instance_id, script)
    response = ssm_client.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": [script]},
    )
    try:
        ssm_client.get_waiter("command_executed").wait(
            CommandId=response["Command"]["CommandId"],
            InstanceId=instance_id,
            WaiterConfig={"Delay": 1, "MaxAttempts": 30},
        )
    except botocore.exceptions.WaiterError as e:
        error = e.last_response.get("StandardErrorContent") or e.last_response.get("StatusDetails") or str(e)
        # The agent adds e.g. "failed to run commands: exit status 1"
        return e.last_response.get("ResponseCode", -1), re.sub(r"\s*failed to run commands: .*$", "", error.strip())
    return 0, ""


def check_linux(resolver: InstanceResolver, instance_id: str) -> str:
    """Return '' for a Linux hybrid instance, else why it can't get keys."""
    if not instance_id.startswith("mi-"):
        return "it's not a hybrid instance (mi-...)"
    platform = resolver.platform_type(instance_id)
    return "" if platform == "Linux" else f"that only works on Linux, not {platform or 'an unknown platform'}"


def setup(resolver: InstanceResolver, instance_id: str) -> None:
    """Set sshd up for the keys that send_key() sends: --send-key-setup."""
    if reason := check_linux(resolver, instance_id):
        logger.error("Can't set %s up for SSH keys, %s", instance_id, reason)
        sys.exit(1)
    code, error = run_script(resolver.ssm_client, instance_id, SETUP_SCRIPT)
    if code:
        logger.error("Failed to set %s up for SSH keys: %s", instance_id, error)
        sys.exit(1)
    logger.info("Set %s up for SSH keys, ec2-ssh sends them to it from now on", instance_id)


def send_key(
    resolver: InstanceResolver,
    instance_id: str,
    login_name: str,
    config: Callable[[], dict[str, list[str]]],
) -> None:
    """
    Send the first key that ssh will offer with the 'ssh -G' config(), for KEY_SECONDS.
    Without the setup, or the permission, ssh can still log in with keys that are already there.
    """
    if reason := check_linux(resolver, instance_id):
        logger.info("Not sending an SSH key to %s, %s", instance_id, reason)
        return
    keys = offered_keys(config())
    if not keys:
        logger.info("Not sending an SSH key to %s, ssh would use none with a known public key", instance_id)
        return

    variables = f"user={shlex.quote(login_name)} key={shlex.quote(keys[0])} name={secrets.token_hex(8)}"
    try:
        code, error = run_script(resolver.ssm_client, instance_id, f"{variables} seconds={KEY_SECONDS}\n{PUSH_SCRIPT}")
    except botocore.exceptions.ClientError as e:
        if e.response["Error"]["Code"] != "AccessDeniedException":
            raise
        logger.warning("Not sending the SSH key to %s: %s", instance_id, e.response["Error"]["Message"])
        return
    if not code:
        logger.info("Sent SSH key %s", fingerprint(keys[0]))
    elif code == NOT_SET_UP:
        logger.info(
            "Not sending the SSH key to %s, it isn't set up for it. Run 'ec2-ssh --send-key-setup %s' once.",
            instance_id,
            instance_id,
        )
    else:
        logger.error("Failed to send the SSH key to %s: %s", instance_id, error)
        sys.exit(1)
