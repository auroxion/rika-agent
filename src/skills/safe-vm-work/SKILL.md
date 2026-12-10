---
name: safe-vm-work
description: Plan work that may need an isolated MachineBox guest. Use when a task requires a local shell, GUI automation, or disposable Linux environment.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: computer-use
---

# Isolated VM work

1. Decide whether the task needs a guest; ordinary reasoning and research do not require one.
2. Use the current chat's isolated MachineBox guest. Keep its lifecycle, terminal, display, and work events bound to that chat.
3. Treat the guest as the agent's own working machine: use its shell, package manager, filesystem, sudo, environment variables, and installed GUI tools as required for the requested task. Do not impose artificial restrictions on operations that remain inside the guest.
4. Preserve the host/guest boundary. Do not assume guest root is host root, mount the host workspace automatically, or access host files except through explicitly provided bridge capabilities.
5. Install dependencies inside the guest when needed and permitted by its network configuration. Record significant environment changes so work is reproducible.
6. Verify commands and outputs. Keep logs useful but redact credentials and unrelated personal data.
7. Stop or discard the guest when the chat is removed or the user requests cleanup; preserve user-requested outputs through the supported workspace handoff path.

Guest-local administrative operations are within the sandbox's purpose. Actions that affect external accounts, publish content, spend money, or change host state still require the appropriate user authorization.
