# 0028. ec2-ssh pushes keys to hybrid instances with an AuthorizedKeysCommand

## Status
Accepted (2026-11-30)

## Context
EC2 Instance Connect only serves EC2 instances, so `ec2-ssh` to a hybrid `mi-` needed a key that was already in `authorized_keys`. SSM Run Command can run scripts as root on the instance, but editing every user's `authorized_keys` from it has risks: root writing through the user's symlinks, races between connections, and a background removal that can lose or keep lines.

## Decision
A one-off `ec2-ssh --send-key-setup mi-...` makes sshd run `/usr/local/libexec/ec2-ssh-keys %u` as `nobody`, through `/etc/ssh/sshd_config.d/ec2-ssh.conf`. That script prints the unexpired keys in `/run/ec2-ssh/USER/`. Every connection to a Linux `mi-` then writes its key there with Run Command, in a new file whose name carries its expiry (60 s, like EC2 Instance Connect), and deletes that user's expired ones. Setup refuses if sshd already has an `AuthorizedKeysCommand` (sshd only runs one), whether from its config or from the service's `sshd -o`. It checks with `sshd -t` and `sshd -T` and rolls back if either fails.

## Consequences
- `authorized_keys` is never changed. If the command fails, sshd still reads `authorized_keys`, and `/run` is emptied on reboot.
- It's on by default, like EC2. A host that isn't set up, or a missing `ssm:SendCommand`, only gets an info message or a warning, and ssh carries on. Each connection takes about 2 s more and leaves an entry in the Run Command history.
- The `mi-` instances that run EC2 Instance Connect, e.g. AL2023 or the Ubuntu cloud images, can't be set up. sshd_configs without the `sshd_config.d` Include are refused.
- SELinux doesn't let sshd's command read `/run`'s `var_run_t` files, so with SELinux the push labels `/run/ec2-ssh` and the user's directory `ssh_home_t`, the type of `authorized_keys`, which the key files inherit (tested enforcing on AL2023). `chcon` is used on every push because `/run` is cleared on reboot. A `semanage fcontext` rule would survive a `restorecon`, but it needs policycoreutils-python-utils, which is often not installed.
- **Alternatives rejected:**
  - Appending to `authorized_keys` as the user, with a timed removal: it works (tried in the lab), but a bug there can lock users out, and the removal can race other connections.
  - An extra `AuthorizedKeysFile`, e.g. `/run/ec2-ssh/%u`: sshd accepts its keys until something removes them, which brings back the timed removal and its races. The command checks the expiry at each login.
  - An opt-in `--mi-send-key` per connection: unlike EC2, and easy to forget. The setup is the opt-in.
