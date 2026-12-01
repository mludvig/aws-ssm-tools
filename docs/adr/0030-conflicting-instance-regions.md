# 0030. Reject conflicting instance regions

## Status

Accepted (2026-12-02). Partially supersedes [ADR 0024](0024-ec2-ssh-proxy-mode.md) and [ADR 0029](0029-shared-instance-targets.md).

## Context

The same instance name can exist in multiple regions. Giving either `NAME.REGION.ssm` or `--region` precedence when they disagree could connect the caller to an unintended instance.

## Decision

The shared instance resolver rejects conflicting explicit regions before AWS lookup and accepts matching regions. Either explicit selector takes precedence over the environment or profile default.

## Consequences

A `--region` saved in a generated `ssh_config` stanza is explicit on every proxy invocation. To select a different region by host name, remove the flag and its value from the installed `ProxyCommand` or change the value to match the host.
