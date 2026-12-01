# 0029. Share `.ssm` targets across instance commands

## Status

Accepted (2026-12-02). Partially supersedes [ADR 0024](0024-ec2-ssh-proxy-mode.md).
[ADR 0030](0030-conflicting-instance-regions.md) supersedes the region suffix's precedence over `--region`.

## Context

`ec2-ssh --proxy` understood `NAME[.REGION].ssm`. A target copied from `ssh` into `ec2-session` or direct `ec2-ssh` could therefore resolve differently.

## Decision

`ec2-session`, `ec2-ssh` (direct and proxy), `ssm-port-forward` and `ssm-tunnel` share the instance resolver's target parsing. A region suffix selects the region before the resolver creates AWS clients, overriding `--region` and the AWS default for both lookup and connection. `NAME.ssm` uses the selected region and both forms use the usual instance matching rules.

## Consequences

An explicit `.ssm` name that has no match ends with an error. Direct `ec2-ssh` still passes an unmatched ordinary host to OpenSSH for alias or DNS resolution.

Parsing in each command would duplicate the region rule. Allowing SSH fallback for an explicit `.ssm` target could redirect a mistyped instance name or region into another SSH connection.
