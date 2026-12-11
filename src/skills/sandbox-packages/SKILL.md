---
name: sandbox-packages
description: Add software to the chat's sandbox container when a task needs something the image does not ship. Use when a command is missing, a file needs a tool that is not installed, or a document has to be rendered, converted or inspected with software the sandbox lacks.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: computer-use
---

# Adding software to the sandbox

The sandbox image is small on purpose: chromium, the X utilities, the control agent and little
else. A real task sometimes needs more, and the way to get it is `sandbox_install`.

1. **Check first that it is really missing.** `command -v pdftotext` or running the command and
   reading the error says whether the tool is absent, or present and failing for another reason.
   Installing something that is already there wastes the person's attention and their bandwidth.
2. **Install the smallest thing that does the job.** One tool beats a metapackage; a package that
   pulls half a desktop beats nothing only when nothing else works.
3. **Ask, and let the tool do the asking.** `sandbox_install` shows the person the package names,
   the package manager and the approximate download size, and waits for their answer. Never run
   `apt-get`, `dnf`, `apk` or `pacman` yourself to get around that: the tool is the permission
   prompt, and a shell install is a silent one.
4. **A refusal is the answer.** If they decline, nothing was installed and nothing will be. Say
   what you could not do without it, and offer the alternative you would take instead. Do not ask
   again in the same task, and do not look for a workaround that does the same thing without
   permission.
5. **Say what you installed.** The install changes the sandbox for the rest of the chat: name the
   packages in your summary so the work can be reproduced, and so the person knows why the next
   run behaves differently.
6. **It stays in the sandbox.** These installs happen inside this chat's container and nowhere
   else. They do not touch the person's machine, and they are gone when the sandbox is reset.
   Anything that must survive belongs in the workspace, not in the container.

If the sandbox has no network, the install cannot reach a package archive. That is a fact to
report, not something to retry.
