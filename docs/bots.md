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

In a group the bot also has to be addressed: a message it receives counts only
when it names the bot (`@username`), replies to one of the bot's own messages, or
is a command. The mention is stripped before the turn, so the agent reads the
sentence rather than the ping. Set the bot's `groupReplyMode` to `every-message`
when the bot's job is to follow the whole group instead.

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
| `/admins` | the host | In a group: its size and everyone who runs it, read from Telegram live. Telegram exposes admins and a count, never the member list, and the reply says so |
| `/whois <user id>` | the host | In a group: one person's role, so a permission question has an answer |
| `/leave` | the host | Leaves the group, after an inline confirmation |
| every other `/command` | Aira's command router | Exactly what the desktop composer does: `/agent`, `/plan`, `/model`, `/skills`, `/compact`, `/clear`, `/new`, `/export`, `/search` |

Destructive commands never run from the text alone: `/cleanworkspace`, `/delete`
and `/leave` send an inline keyboard and only act when the owner taps it. The
group commands answer in a private chat by saying where they belong, and a bot
without admin rights says Telegram will not tell it about the group rather than
reporting an empty list.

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
answer before the bot is reachable. Send `{"text": "...", "group": true}` and it
answers the group question instead: an unaddressed message comes back as a
`test ignored` entry that explains how to be addressed, and an addressed one runs
the turn with the mention stripped. What you try there is what the group does.

A bot's `groupReplyMode` is `addressed` (the default) or `every-message`; the API
accepts and returns it in both camelCase and snake_case.

## Verifying a change

`src/micro/bot-hosts/tests/live_bots.py` drives the real bridge against three
local fakes, a Docker Engine socket, an OpenAI-compatible provider and the Bot
API, so nothing leaves the machine and no real bot is involved. It proves what
the unit tests cannot: the poll loop runs, a stranger is ignored, one thinking
message is edited in place (the edits land on the id Telegram returned for that one
message, and the private chat gets exactly one send), the answer comes back through a provider, the chat
is stored as an ordinary Aira conversation, a group is answered only when
someone addresses the bot, and switching the group mode takes effect without a
restart. It exits 77 when the fakes cannot start here, which `python3 check.py`
reports as a skip with the reason.

The unit suite beside it, `src/micro/bot-hosts/tests/test_bot_hosts.py`, covers the pieces: chunking
and HTML escaping, the owner gate, the command router and the retired commands,
the confirm buttons, the second-message line, the manager's start and stop, and
the group addressing rules.

## Parity with rika's Telegram bot

Read this section to tell whether the port is finished without reading the tests.
It has three lists: what is identical, what is deliberately different and why, and
what is still missing.

### Identical to rika

- `getUpdates` long polling, 25 s timeout, no webhook.
- The owner gate on the sender id, silent for strangers, plus the setup mode that
  reports the sender's id when no owner is saved yet.
- One "thinking" message edited in place, a braille spinner, a Stop button on it,
  and the run's work log under the spinner.
- `/start` `/help` `/status` `/stop`, with rika's wording for the busy case
  ("Another task is already running. Please wait.").
- 4000-character chunking and HTML parse mode.
- One turn at a time per conversation, enforced by the bridge's own run lock.
- `__SEND_FILE__` delivery: files the turn wrote come back to the chat as
  documents, at most five per turn.
- Photos to vision, text documents inlined, PDFs converted: the same attachment
  path a file picked in the desktop window uses, so inlining and describing stay
  the bridge's decision rather than the bot's.
- The 30 s rate-limit countdown in the same message, with Stop and Retry now, then
  one retry. The bridge classifies the failure and its `retry_after` sets the wait,
  so nothing is pattern-matched from prose.
- Uploaded files land on disk for the turn to read, and a conversation keeps the
  newest twenty of them.

### Deliberately different, and why

| rika | Aira | why |
| --- | --- | --- |
| Rika's admin commands (`/providers`, `/addkey`, `/reload`, `/memory`, …) | Aira's own command router (`/model`, `/skills`, `/plan`, `/agent`, …) | The bot runs Aira's engine, so it answers with Aira's surface. Two command vocabularies in one product is a support burden, not a feature. |
| Answered every message it received in a group | Answers a group only when named (`@username`), replied to, or commanded; `groupReplyMode: "every-message"` on the bot says otherwise | A bot that hears a group with its privacy mode off would reply to two colleagues arranging lunch. That is the kind of thing a user has to apologise for, so the quiet mode is the default. |
| A fixed 800 ms edit throttle | The edit rhythm starts at 800 ms and stretches to 1.5 s after 20 s and 2.5 s after 60 s; a Telegram 429 pauses the bubble for exactly the time it asks | Telegram throttles edits to one message, so a flat throttle spends a long run's budget on spinner frames and starts collecting 429s. |
| No way to try the bot before it is live | The test console runs a real turn and shows what Telegram would have received, including `group: true` to see what a group would ignore | Setting a bot up otherwise means finding out in a live chat whether it behaves. |
| No uploads kept | The newest twenty uploads per conversation are kept | Enough for a follow-up question about the last few files, without a chat directory that grows forever. |

### Still missing

- **Voice notes.** Aira has no transcription path to route them through, so the bot
  says so in one line rather than half-wiring a second provider surface. This is
  the one item on rika's list left out on purpose.
- **A second transport.** Records carry a `transport` field validated against
  `SUPPORTED_TRANSPORTS` in `bot_hosts.models`, so a webhook or Slack host would be
  a new module plus one entry there, not a change to the runtime path.
- **The full member list.** `/admins` reports the group's size and everyone who
  runs it, but the Bot API exposes admins and a count, never the member list, so
  the bot cannot name ordinary members. `/whois <id>` answers for one person when
  you have their id.

Everything else the port needs is in the runtime path itself: the engine, tools,
approvals, memory and provider profiles are the desktop's, so a bot conversation
is not a reduced version of a chat.
