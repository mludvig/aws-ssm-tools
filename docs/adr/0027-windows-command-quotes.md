# 0027. ec2-session escapes double quotes in -c for Windows

## Status
Accepted (2026-11-30)

## Context
On Windows instances the SSM agent splits the AWS-StartInteractiveCommand command as a Windows command line (CommandLineToArgv rules), so a bare `"` is dropped and `\"` is a literal quote. `Write-Output "dq x"` printed `dq` and `x` on separate lines; we documented "use single quotes" instead.

## Decision
When `-c` is given and the instance's SSM PlatformType is `Windows`, ec2-session sends each `"` as `\"` and doubles the backslashes directly before it. Other backslashes, Linux instances and `--document-name/--parameters` are left alone.

## Consequences
- The command reaches PowerShell as typed: double quotes, `'say "hi"'` and `"C:\temp\"` checked on Windows Server 2022, 2025 and a hybrid `mi-`. Without the doubling, `"C:\temp\"` was an unterminated string.
- Someone who escaped quotes by hand for the agent now gets them escaped twice. A PlatformType that SSM doesn't report gets no escaping.
- **Alternatives rejected:**
  - Documenting single quotes only: the command isn't "as typed", and scripts with `"` break.
  - An opt-in flag: there's no case where the unescaped quotes are wanted.
