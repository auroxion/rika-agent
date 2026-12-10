---
name: safe-sandbox-work
description: Plan work that may need an isolated sandbox container. Use when a task requires a local shell, GUI automation, or a disposable Linux environment.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: computer-use
---

# Isolated sandbox work

1. Decide whether the task needs a sandbox; ordinary reasoning and research do not require one. A task that only needs a shell or a text tool does not need a desktop either.
2. Use the current chat's isolated sandbox container. Keep its lifecycle, terminal, display, and work events bound to that chat.
3. Treat the sandbox as the agent's own working machine: use its shell, package manager, filesystem, sudo, environment variables, and installed GUI tools as required for the requested task. Do not impose artificial restrictions on operations that remain inside the sandbox.
4. Preserve the boundary. The sandbox shares the host kernel, so it is isolation and not a virtual machine: do not assume sandbox root is host root, do not mount the host workspace, and do not reach host files except through explicitly provided bridge capabilities.
5. Prefer automation over pixels for web work. Navigate and read pages through the browser's DevTools endpoint, and use the display only for applications that have no other interface.
6. Install dependencies inside the sandbox when needed and permitted by its network configuration. Record significant environment changes so work is reproducible.
7. Verify commands and outputs. Keep logs useful but redact credentials and unrelated personal data.
8. Stop or discard the sandbox when the chat is removed or the user requests cleanup; preserve user-requested outputs through the supported workspace handoff path.

Sandbox-local administrative operations are within the sandbox's purpose. Actions that affect external accounts, publish content, spend money, or change host state still require the appropriate user authorization.
