# Changelog

## 3.2.0 (2026-12-02)

### Breaking changes
- A `NAME.REGION.ssm` target and an explicit `--region` must agree, including in an `ec2-ssh` ProxyCommand. To select the region per host, remove `--region` from the stanza. See [the ssh_config recipe](HOW-TO.md#to-reach-an-instance-in-another-region).

### Changes
- The tools now require boto3 1.37.0 or newer and botocore 1.37.27 or newer so they can resolve AWS sovereign cloud endpoints.
- `ec2-session`, direct `ec2-ssh`, `ssm-port-forward` and `ssm-tunnel` now accept `NAME[.REGION].ssm` instance targets, as `ec2-ssh --proxy` already did. See [the target examples](HOW-TO.md#to-name-the-target-instance).
- `ec2-ssh` pushes the SSH key to Linux hybrid instances (`mi-...`) too, with SSM Run Command, after a one-off `ec2-ssh --send-key-setup mi-...`. The setup adds an sshd `AuthorizedKeysCommand`; `authorized_keys` is never changed. Without the setup or `ssm:SendCommand`, ssh logs in with the keys already there, as before. See [HOW-TO.md](HOW-TO.md#to-push-keys-to-a-hybrid-instance).

### Fixes
- `ec2-ssh` labels temporary SSH keys on Linux hybrid instances so sshd can read them when SELinux is enforcing.
- `ec2-session -c` on Windows instances keeps the double quotes in the command. Before, the SSM agent stripped them, so e.g. `Write-Output "a b"` printed `a` and `b` on separate lines.

## 3.1.0 (2026-11-27)

### Breaking changes
- **`-l` is no longer `--list`** in ssm-port-forward and ssm-tunnel either, so `--list` is long-only in every tool. 3.0.0 wrongly said this had already happened.
- **ssm-port-forward listens on a free port** when no local port is given, instead of the remote port number. The plugin prints which one. Use `--local PORT` for a fixed one.

### Changes
- ssm-port-forward takes `--remote [HOST:]PORT` and `--local [HOST:]PORT`, and ssh's `-L [BIND:]PORT:HOST:HOSTPORT`. It can listen on any address, e.g. `--local 0.0.0.0:8080` for other hosts to connect.
- `--list` and the target picker cut cells wider than 50 columns, so a very long name no longer pushes the host names and IP addresses off the screen.
- All tools warn when session-manager-plugin is older than 1.2.764.0, which AWS will soon stop supporting.
- ec2-session, ecs-session and ssm-port-forward end the session within about 30 s when its instance or task stops, instead of hanging. They check the target every 10 s with `ssm:GetConnectionStatus`.
- `ec2-ssh --print-ssh-config` prints an ssh_config stanza, after which plain ssh, scp, rsync, sftp, git, VS Code and Ansible reach instances as `i-…`, `mi-…`, `NAME.ssm` and `NAME.REGION.ssm`. It runs the new `ec2-ssh --proxy`, which sends the key and starts the session without the AWS CLI.
- ec2-ssh sets `ServerAliveInterval=15` unless the ssh_config or `-o` sets one, so ssh exits by itself about a minute after the SSM connection dies instead of hanging.
- [HOW-TO.md](HOW-TO.md) has short recipes for every tool.
- On Windows, the tools no longer run an `ssh.exe`, `aws.exe` or `session-manager-plugin.exe` that happens to be in the current directory, and neither do ssh's ProxyCommand and the plugin they start.

### Fixes
- `scp -S ec2-ssh` and `sftp -S ec2-ssh` work again with OpenSSH 9's scp, which uses SFTP by default. Before, they failed with "ssh -G failed: You must specify a subsystem to invoke".
- ec2-ssh starts the session in the region it found the instance in, even when `AWS_REGION` is set to another region. The AWS CLI prefers `AWS_REGION`, which the tools don't use.

## 3.0.0 (2026-11-25)

A reliability, security and consistency pass over all the tools. The decisions behind each change are in [docs/adr](docs/adr).

### Breaking changes
- **Python 3.11 or newer is required.** Python 3.10 reached end of life in October 2026; on 3.10, pip keeps installing 2.2.1.
- **`-l` is no longer `--list`** in ec2-session or ecs-session. `-u`, `-l`, `--user` and `USER@INSTANCE` are now the same login option everywhere. `--list` is long-only there.
- **`--reason` has no short form** any more: `-r` is gone from ec2-session and ssm-port-forward. ssm-tunnel keeps `-r` for `--route`.
- **ssm-tunnel: `--up-down` is just a script path.** It runs without a shell as `SCRIPT up|down DEVICE LOCAL REMOTE [ROUTE ...]`. Update `ssm-tunnel-agent` on your instances; ssm-tunnel warns when the agent is too old.
- **ecs-session `-c` runs through `/bin/sh -c`**, so pipes and quotes work. For containers without a shell (distroless), use `ecs-session CONTAINER -- COMMAND [ARG ...]`.
- **ec2-session `-c '"…"'`**: the outer-quote workaround from #43 is no longer needed, and the quotes now reach the shell.
- An empty `--reason ""` is now an error, and so is anything StartSession would reject (over 256 characters, more than one line).

### Changes
- Sessions killed or cut off no longer hang or leave the terminal broken. ec2-session and ecs-session run session-manager-plugin themselves and restore the terminal. All tools warn when the plugin is too old to support `Enter ~.`.
- ec2-ssh parses its command line the way ssh does, logs in as the user ssh would use, quotes its ProxyCommand, sends the key that ssh will offer, and gets a new `--gen-key`.
- Hybrid managed instances (`mi-…`) work by name and with ec2-ssh. A self-reported host name can no longer take over another instance's Name.
- The target picker selects the row it shows, falls back to a numbered prompt, and handles ambiguous names. Status output stays off stdout.
- ecs-session can run as a user other than root (`-u`), handles tasks without an ENI, matches case-insensitively, explains skipped containers and gives hints for ECS Exec errors.
- ssm-tunnel gets its own session and detects a dead agent. It exits and cleans up when killed, and runs nothing through a shell.
- Ports, the local port and `--reason` are checked before a session starts.
- The `aws sso login` hint only appears for SSO profiles. botocore's tracebacks are hidden unless `--debug` is given (#53).
- Windows: ec2-ssh works, ec2-session and ecs-session return the plugin's exit code after Ctrl-C, and ssm-tunnel says it's Linux only. macOS: Ctrl-Y no longer ends ec2-session and ecs-session sessions.
- CI tests Python 3.11–3.15, runs the tests on Windows and macOS, and smoke-tests the Windows exes. Release files are published as they were tested, with SHA256SUMS and a build provenance attestation.

### Known issues
- ec2-session and ecs-session don't return the remote command's exit code (aws/session-manager-plugin#59). In scripts, use `ec2-ssh INSTANCE COMMAND`.

## Older releases
See [GitHub releases](https://github.com/mludvig/aws-ssm-tools/releases).
