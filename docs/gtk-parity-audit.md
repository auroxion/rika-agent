# GTK client: what it had that the web does not

The GTK client (`src/gtk/`, about 8.8k lines of Python across 15 modules) is broken and will be
deleted. It is read here as a reference only: nothing was built, run or fixed. Every item below is
compared against the web tree (`web/src/`) and the bridge routes it can call, and each one is
either **keep** (worth rebuilding in the web), **covered** (the web already does it) or **drop**
(not worth carrying).

Ranked by what a user loses without it.

## Keep

### 1. A real terminal bound to the chat's VM
`src/gtk/aira_gtk/terminal.py`. A VTE terminal whose only backend is the approved MachineBox guest
terminal, never a host shell: it waits for an approval nonce, offers "Start this chat's VM" when the
machine is not running, streams frames over the chat socket (`_send_terminal_frame`,
`_terminal_status_loaded`, `window.py:2632-2660`), and can be detached into its own window. The
bridge already routes `/shell` to it (`handle_message`, `aira_backend.py:8345-8352`), and the web
composer sends `/shell` today, but the web has no terminal surface at all: the user gets a message
saying "the interactive terminal is ready in the chat header" with nothing in the header.

Rebuild: an xterm.js panel in the chat, over the same frames, with the same start-the-VM prompt.

### 2. Branches: switch, archive, restore
`panels.py:895-963` (`BranchesContent`), routes `GET /conversations/{id}/branches` and
`POST .../branches/select|archive|restore`. The web can fork a reply into a new chat
(`Thread.tsx:56`, `MessageActions.tsx:37`) but cannot go back to an earlier alternative reply,
archive a branch, or restore one. The bridge supports all three; nothing in the web calls them.

### 3. Per-chat tool permissions and the tool registry
`panels.py:415-514` (`ToolPolicyContent`): per-category ask-first / never policy for one chat, plus
a listing of every registered tool with its timeout, whether it mutates, and its approval mode
(`GET /agent-tools`, `state.tool_policy` in `GET /conversations/{id}/state`). The web calls neither
route. Approvals do arrive in the web as blocks, but the user cannot say "never ask me about this
category again" for a chat.

### 4. Skill creator with a review gate, and per-chat skill activation
`window.py:2768-2895`: a "Draft template" action that turns a described workflow into a
deterministic Markdown skill (`POST /skills/{chat}/draft`), shows it in an editor that is read-only
until the draft arrives, and only then enables "Save reviewed skill" (`POST /skills/{chat}/save`).
Skills are then activated for that chat (`POST /skills/{chat}/activate`, `DELETE /skills/{chat}/{id}`),
with their Markdown digest-checked before use. The web Skills page is global CRUD over a form
(`Skills.tsx`) and calls none of the chat-scoped routes.

### 5. First-run onboarding, identity and provider setup
`onboarding.py`, `profile_preview.py`, `window.py:1083-1235`: a first-run flow that lists the
provider catalog (`GET /api/onboarding`, `/api/capabilities`), takes the key straight into the OS
keyring, and collects display name and a local avatar (`PUT /api/customization`), then marks setup
complete (`POST /api/onboarding/complete`). The web has `BridgeGate` for the locked case and nothing
else: no first-run setup, no name, no avatar. The four routes are unused by the web.

### 6. Encrypted store controls and a real restore path
`settings.py` uses `POST /api/security/enable` and `POST /api/security/lock`; the web can only
unlock (`BridgeGate.tsx:35-50`). GTK also imports a full encrypted backup
(`POST /api/recovery/import-full`) and can restore or reset (`/api/recovery/restore`,
`/api/recovery/reset`). The web Data panel can back up and export but has no way to restore anything,
which makes its own backups close to useless.

### 7. Chat export, import and duplicate
`window.py:2486-2570`: duplicate a chat (`POST /conversations/{id}/duplicate`), export it to a file
(`GET /conversations/{id}/export`), and import one back (`POST /conversations/import`). The web has
none of the three. Export is the cheapest and most useful of them.

### 8. Slash-command completion in the composer
`window.py:747-925`: typing `/` opens a popover of commands and matching skills, Tab completes,
Up/Down move, Escape closes; `/skills ` offers skill names (`GET /skills/{chat}`). The bridge sends
the whole catalog as a `commands` frame on connect (`aira_backend.py:8562`) and the web ignores it,
so `/agent`, `/plan` and `/shell` work only if typed exactly right from memory.

### 9. Chat density, a declared setting the web ignores
`window.py:513-560` steps `appearance.chat_density` from the chat menu and applies it. The setting is
declared in settings-console and appears in the web's generic runtime panel, but no web code reads
it, so changing it does nothing. Either apply it or stop advertising it.

### 10. VM snapshots and preview
`window.py:2354-2366`, routes `GET /api/machine/status/{chat}`, `GET /api/machine/preview/{chat}`,
`POST /api/machine/snapshots/{chat}` and `.../restore`. GTK shows what the guest is doing and can
snapshot and roll back. The web streams live frames during a run (`AgentLens.tsx`) and has no
snapshot or restore.

### 11. Desktop notification when a run finishes
`window.py:1919-1931` (`_notify_work_event`). The web only has in-app toasts
(`components/common/Toasts.tsx`), so work that finishes while the tab is in the background is silent.
A `Notification` call under the same condition covers it.

### 12. Keyboard shortcut help
`window.py:483-508`: a shortcuts window listing New chat, New window, Settings and this help, plus
send and newline. The web has a command palette (`CommandPalette.tsx`) but no list of what the keys
are and no help surface.

## Covered by the web already

- Fork a reply, retry a failed turn, copy a message, rename a chat, remove a chat
  (`MessageActions.tsx`, `Thread.tsx`, `Sidebar.tsx`). The remove dialog still says "removed from
  this browser", which reads like the local store rather than the bridge; worth a wording fix.
- Confirmation, choice and plan blocks, guard notices, citations, working steps
  (`BlockList.tsx`, `CitationList.tsx`, `WorkingSteps.tsx`) against GTK's `_append_block_card`,
  `_append_guard_card`, `_append_citations_card`, `_append_step_card`.
- MCP servers, memory, scheduled tasks, workspace changes and artifacts
  (`BridgeMcpSection`, `BridgeMemorySection`, `BridgeAutomationSection`, `ChatFiles`) against
  `McpContent`, `MemoryContent`, `ScheduledTasksContent`, `WorkspaceContent`.
- The agent lens, live frames (`AgentLens.tsx`) against `lens.py`, minus the timeline scrubber,
  which is folded into item 10.
- Settings as declared by settings-console, rendered generically
  (`BridgeRuntimeSection.tsx` against `build_settings_page`).
- Attaching a file, a directory and a cloned git repository: the web composer attaches files and
  directories (`Composer.tsx`); the git-clone attachment (`POST /api/attachments/git`) has no web
  surface, which is the one gap in this group.

## Drop

- Multiple windows (`_request_new_window`). Browser tabs do this.
- The chat-menu theme swatches and About dialog. Settings owns appearance and nothing needs About.
- `demo.py` and the demo slash commands. The demo path is what the web replaced.
