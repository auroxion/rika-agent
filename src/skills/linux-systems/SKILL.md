---
name: linux-systems
description: Diagnose and operate Linux systems using reproducible shell workflows, package and service inspection, permissions, and system-level reasoning.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Linux systems

1. Identify distribution, release, architecture, init system, kernel, filesystem, package manager, privilege level, and whether the environment is a host or disposable guest.
2. Inspect before changing: service status, logs, mounts, processes, package state, disk space, permissions, and relevant configuration.
3. Prefer native package-manager operations and documented service controls. Check command availability and distro differences before giving commands.
4. Explain commands that alter boot, storage, networking, users, permissions, or security posture. Use dry-run or read-only inspection first where possible.
5. Make backups of configuration before editing and preserve ownership, mode, SELinux/AppArmor labels, and atomicity.
6. Validate each change with the relevant status command, logs, and a functional check. Include rollback steps for risky changes.
7. Distinguish host-level changes from guest-local changes. Never assume a sandbox command affects the host or vice versa.

Do not run destructive disk, bootloader, firewall, or recursive permission commands without explicit user intent and a clear target.
