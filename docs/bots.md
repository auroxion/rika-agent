# Chat-app bots

A bot is a second way into the same Aira. A Telegram message runs through the
desktop bridge's normal `handle_message` path, so the same router, provider
stream, agent loop, tools, approvals and conversation history apply. The bot is a
transport, not a second agent: nothing about the answer changes because it was
typed in Telegram instead of the desktop window.

```
Telegram  ──long poll──▶  bot_hosts.BotHost  ──sink.send_json──▶  bridge handle_message
   ▲                                                                      │
   └──────────── one edited message (LiveBubble frames) ◀──────────────────┘
```

## What a conversation looks like

Each Telegram chat maps to one Aira conversation, titled
`@<bot>: <first line of the message>`. It shows up in the desktop chat list like
any other chat, with the full transcript, artifacts and approvals.

The conversation id is `bot-<bot id>-<chat id>` in a private chat and
`bot-<bot id>-<chat id>-<sender id>` in a group. Two people in one group
therefore have separate histories: the agent never mixes them up and neither
person reads the other's transcript. Replies always go to the group, never to a
private chat. The owner gate still decides who the bot answers at all.

One message per turn is sent and then edited in place:

- `<agent> is thinking…` with a `⏹ Stop` button, sent as soon as the update
  arrives, followed by the `typing` chat action.
- Work-log lines (tool calls, tool results, steps, notes) are appended under a
  spinner while the run is in flight. Edits are throttled to one every 800 ms so
  Telegram's rate limit is never the reason a turn stalls.
- The final answer replaces the bubble, chunked at 4000 characters on paragraph
  boundaries when it is long, with Markdown rendered as Telegram HTML.
- Approvals and choices arrive as inline keyboards. A `confirm` block becomes
  Approve/Cancel, a `choice` block becomes one button per option, and a question
  block is answered by the next text message in that chat.
- `/stop` or the Stop button cancels the running turn.
- Files the turn wrote are sent back to the chat as documents (up to five, newest
  first, 20 MB each), which is what rika's `__SEND_FILE__` marker did. A
  conversation export goes back the same way.
- A rate-limited turn says so, counts down from 30 seconds in the same message
  with `Retry now` and `Stop`, then retries once. `Retry now` skips the wait.

Up to two turns run at once per chat; a third message gets "Another task is
already running. Please wait."

## Owner gate

A bot with no owner ids is in setup mode: it answers every sender with their
Telegram user id and nothing else, so the owner can copy it into the app. Once
owner ids are saved, anyone else is ignored silently, including button presses.
That is the same rule the Telegram bot in rika used: a stranger learns nothing
about the bot.

## Commands

| Command | Handled by | What it does |
| --- | --- | --- |
| `/start`, `/help` | the host | Bot name, agent name, the bot's commands and Aira's |
| `/status` | the host | Host state, owner ids, runs, message counts, last error, the model and where that choice came from, and the model that answered the last turn (read from the assistant message, where the bridge records it) |
| `/whoami` | the host | Your Telegram user id |
| `/stop` | the host | Cancels the running turn, or says nothing is running |
| `/providers` | the host | Every model this bot can use |
| `/memory` | the host | What Aira remembers, numbered |
| `/remember <text>` | the host | Saves an approved memory entry |
| `/forget <number>` | the host | Archives one entry from `/memory` |
| `/files` | the host | Files in this chat's workspace |
| `/cleanworkspace` | the host | Deletes them, after an inline confirmation |
| `/history [count]` | the host | This conversation's own messages, the same ones the desktop window shows |
| `/delete` | the host | Deletes the conversation and its history, after an inline confirmation |
| every other `/command` | Aira's command router | Exactly what the desktop composer does: `/agent`, `/plan`, `/model`, `/skills`, `/compact`, `/clear`, `/new`, `/export`, `/search` |

Destructive commands never run from the text alone: `/cleanworkspace` and
`/delete` send an inline keyboard and only act when the owner taps it.

### Commands rika had that Aira answers differently

| rika | Aira |
| --- | --- |
| `/addkey` | Refused: keys belong in the operating-system keyring from the app, not in a Telegram thread and this bot's log |
| `/reload` | Not needed: Aira reads its settings on every run |
| `/pinmemory` | `/remember` |
| `/unpinmemory`, `/deletememory` | `/forget`: memory entries are archived, not pinned |
| `/broadcast` | Refused: a bot answers its owners only, so a broadcast would just message the owner |
| `/watch`, `/autowatch`, `/watchers`, `/stopwatch`, `/wakelog` | Aira's scheduler owns recurring work; `/status` shows what is running |

## Transports

`telegram-polling` is the shipped transport: `getUpdates` long polling with a
25 second timeout, no inbound network port, no public HTTPS URL and no webhook
registration. A self-hosted Bot API server can be pointed at with
`AIRA_TELEGRAM_API_BASE`.

Webhooks are deliberately absent. A desktop app cannot receive one without a
public endpoint, and polling keeps the bot working behind NAT with no
configuration.

## Tokens

The BotFather token is written to the operating-system keyring under
`keyring://aira-desktop/bot-token-<bot id>`. The database stores that reference
and nothing else, and the store rejects a raw token. The app only ever shows the
masked form. Deleting a bot removes the keyring entry; revoke the token with
BotFather as well if you are done with it.

## Persistence

Two tables, schema version 13 of the desktop store:

- `bots` — name, username, token reference, transport, agent name, instruction,
  skill ids, owner ids, enabled flag, timestamps.
- `bot_logs` — one row per inbound update and outbound message, capped at 500
  rows per read in the app's traffic panel.

## HTTP surface

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/bots` | Every bot with live host state and message counts |
| `POST` | `/api/bots` | Create a bot; the token goes straight to the keyring |
| `GET` | `/api/bots/{id}` | One bot |
| `PUT` | `/api/bots/{id}` | Update; restarts the host when it is enabled |
| `DELETE` | `/api/bots/{id}` | Stop, delete, drop the keyring entry |
| `GET` | `/api/bots/{id}/logs` | Recent traffic |
| `POST` | `/api/bots/{id}/test` | Run one real turn, return what Telegram would have received |
| `POST` | `/api/bots/{id}/start` | Start polling (enables the bot) |
| `POST` | `/api/bots/{id}/stop` | Stop polling, keep the bot |

The test console sends nothing to Telegram and does not count against the bot's
message stats. It runs the real pipeline, which is the point: you see the actual
answer before the bot is reachable.

## Parity with rika's Telegram bot

| rika on Telegram | Aira bots |
| --- | --- |
| `getUpdates` long polling | Same, 25 s timeout, no webhook |
| Owner gate on the sender id, silent for strangers | Same, plus setup mode that reports the sender's id |
| One "thinking" message edited in place | Same, plus the full work log under the spinner |
| Braille spinner, 800 ms edit throttle | Same |
| Stop button on the thinking message | Same, inline keyboard |
| `/start` `/help` `/status` `/stop` | Same, plus `/whoami` |
| Rika's own admin commands (`/providers`, `/addkey`, `/reload`, `/memory` …) | Aira's own command router (`/model`, `/skills`, `/plan`, `/agent` …) |
| 4000-character chunking, HTML parse mode | Same |
| Per-user concurrency limit | One turn per conversation, gated by the bridge's own run lock; a second message gets rika's "Another task is already running" line |
| `__SEND_FILE__` delivery back to the chat | The files the turn wrote in the chat workspace are sent back as documents |
| Photos to vision, text documents inlined | Same, through the desktop's own attachment path: a photo becomes an image attachment and is described by the vision model before the request, a text file is inlined, and a PDF is converted by the same code a picked file uses |
| 30s rate-limit countdown with Stop / Retry now | Same countdown in the same message, then one retry; `Retry now` ends the wait early. The bridge classifies the failure and its `retry_after` sets the wait, so no text is pattern-matched |
| Rika's agent loop with `end_thinking` | Aira's own agent loop, tools and approvals |
| Rika's config, memory and provider stack | Aira's: same conversations, skills, tools and provider profiles as the desktop window |

The last three rows are the point of the port. The Telegram behaviour is
reproduced, but the engine underneath is Aira's, so a bot conversation has the
same memory, skills, approvals and tool access as a desktop chat.

## Not in this release

- Voice notes: Aira has no transcription path to route them through, so the bot
  says so in one line instead of half-wiring a second provider surface. This is
  the one item on rika's list left out on purpose.
- A second transport. Records carry a `transport` field validated against
  `SUPPORTED_TRANSPORTS` in `bot_hosts.models`, so a webhook or Slack host would
  be a new module plus one entry there, not a change to the runtime path.
