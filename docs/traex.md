---
type: design
title: Traex CLI session route
description: Independent TraeCode provider adapter with exact session continuation and native permission defaults.
---

# Traex CLI session route

[`scripts/traex_session.py`](../scripts/traex_session.py) connects the existing
[conversation workspace](DESIGN.md#chat-sessions) to Traex (TraeCode CLI,
also exposed as `traecli`). It is an independent provider adapter and adds
one stock route; it does not change the runtime, shell, or Feishu transport.

## Configuration

Use the installed CLI's existing login. Check `traex --version` and
`traex login status`; a missing login requires operator action, not an
adapter-initiated login or another identity. Credentials remain in the CLI's
store. Python 3 is required.

New installations include `/traex` in `config.json`. The binary writes the
adapter to `~/.slashie/scripts/traex_session.py` on startup, so the stock route
works without a repository checkout. The stock command is:

```sh
TRAEX_ECOSYSTEM=1 python3 "$HOME/.slashie/scripts/traex_session.py"
```

The stock route enables the official ecosystem so installed official plugins,
including the Feishu/lark plugin, are visible to non-interactive turns. It does
not install plugins, grant scopes, or change identity; install and authorize
the plugin separately.

Existing configurations created before this route was added keep their saved
routes. Add the entry once; the prefix can be changed:

```sh
slashie route add /traex --session chat --timeout 3600 --cmd 'TRAEX_ECOSYSTEM=1 python3 "$HOME/.slashie/scripts/traex_session.py"'
```

Use absolute interpreter/script paths, or include the interpreter directory in
Slashie's `process_path`. The script requires an existing
`SLASHIE_SESSION_DIR`, supplied by `--session chat`; it never falls back to
the user's home workspace. The runtime owns directory creation and serializes
each chat/topic's work. Follow-ups use the normal queue policy, not managed
Codex steering.

`TRAEX_CLI` selects one executable path, taking precedence over `traex` on
`PATH` and the fallback `~/.local/bin/traex`. It is a path, not a shell command.
`TRAEX_MODEL` optionally passes one readable native model name unchanged via
`--model` on both first and resumed calls. Unset or empty uses the provider's
configured model. Use names reported by the installed CLI's `traex models`,
not another provider's model IDs.

For example, set these values in the trusted route command:

```sh
TRAEX_CLI="/absolute/path/to/traex" TRAEX_MODEL="Native Model Name" python3 "/absolute/path/to/slashie/scripts/traex_session.py"
```

`TRAEX_SANDBOX` optionally selects `read-only`, `workspace-write` or
`danger-full-access` through the native top-level `--sandbox` option on both
first and resumed calls. Unset or empty adds no sandbox flag and preserves
the native default. Other values fail before launching the CLI. Only set this
in the trusted local route configuration, never from incoming message text.

For explicitly authorized local Mac execution without the OS sandbox:

```sh
TRAEX_SANDBOX=danger-full-access python3 "/absolute/path/to/slashie/scripts/traex_session.py"
```

This mode allows tools to access files and the network with the operator's
Mac user permissions, including existing Keychain credentials. It is not
workspace isolation and must be an explicit operator choice. It does not
downgrade the Keychain, export credentials or change the account identity.
The adapter adds no approval-bypass, permission-mode, hook-trust, tool-allowlist
or authentication flags; native command rules remain in force. A denied
operation never triggers an automatic sandbox change or elevated retry.

`TRAEX_ECOSYSTEM=1` passes the native top-level `--enable trae_ecosystem`
option on both first and resumed calls, exposing installed official plugins
to non-interactive execution. Unset, empty or `0` adds no feature override;
other values fail before launch. Configure this in the trusted route, not
from incoming message text:

```sh
TRAEX_ECOSYSTEM=1 python3 "/absolute/path/to/slashie/scripts/traex_session.py"
```

Install and enable the official plugin and connect its service separately
with the installed CLI. This option does not install plugins, grant scopes,
export credentials or change identity. Plugin availability and connector
status alone do not establish that a tool process received official credentials;
verify the effective identity and actual delivery before declaring success.

## Input and continuation

The adapter forwards `SLASHIE_PROMPT` verbatim as one argv value, preserving a
route's preamble, multiline arguments, whitespace and original source link.
`SLASHIE_ARGS` is used only when `SLASHIE_PROMPT` is absent. A blank prompt
fails before starting the provider. Shell metacharacters remain data, and
provider stdin is closed with `DEVNULL`. A source link is not copied history
or a permission grant; any context read needs the agent's authorized tools.

The native invocation shapes are:

```sh
traex [--enable trae_ecosystem] [--sandbox MODE] exec -C DIR --json --skip-git-repo-check [--model MODEL] -- PROMPT
traex [--enable trae_ecosystem] [--sandbox MODE] -C DIR exec resume --json --skip-git-repo-check [--model MODEL] -- SESSION_ID PROMPT
```

`exec resume --help` has no `-C` option, so resumed calls put it before `exec`.
The `--` separator protects prompts and IDs from option interpretation.
`--skip-git-repo-check` permits conversation workspaces outside Git; it does
not bypass tool permissions.

A successful JSONL turn atomically saves only `{"session_id": "UUID"}` in
`traex-session.json` inside that chat/topic workspace, with mode `0600`.
`SLASHIE_CONTINUE=1` requires that marker and resumes exactly its UUID, never
`--last`, a session picker, a thread name, or a global latest-session lookup.
The returned ID must match on continuation. Different chats and topics keep
independent markers; no provider marker is shared with Doubao or Codex.

Success requires zero process exit, a valid `thread.started.thread_id`,
`turn.started` and `turn.completed`. Only the last completed
`agent_message.text` is printed; reasoning and tool output are not forwarded.
An otherwise successful silent turn is allowed. Startup diagnostic items
before `turn.started` do not by themselves fail a completed turn. Top-level
`error`, `turn.failed`, an error item during the turn, malformed JSONL, invalid
or changed IDs and incomplete output fail without creating or replacing the
old marker. Missing executable/workspace and corrupt saved markers also fail.
Slashie's existing exit gate then leaves a failed first route unmapped.

No prompt, answer, or JSONL transcript file is saved by the adapter, including
when `SLASHIE_RECORD_TURNS` is set. Traex still owns its native session storage.
The marker does not participate in the runtime's atomic `state.json` write:
if execution is interrupted between these writes, the existing runtime
mapping remains authoritative. Provider acceptance after interruption is
uncertain and the adapter does not silently pick a latest session to recover.

## Delivery ownership

Keep the existing default `reply_mode: agent`. Traex may send text only through
its own already-authorized tools, under the user's requested scope. Slashie
owns all acceptance, queue and completion reactions. A prompt may prepend a
delivery requirement before the preserved `$SLASHIE_PROMPT`, as described in
[default delivery requirements](doubao.md#default-delivery-requirements), but
must not grant permissions, change identity, or claim a send from CLI output.
An explicit no-reply request takes precedence.

This adapter does not establish that Traex can send as the Feishu user.
Provider login, successful text output and a saved session ID prove no
messaging scope. Authorized send tools and original-message/thread readback
remain separate acceptance checks. No automatic send grants are made.

## Verification

The Linux [CI matrix](ci.md) runs the network-free adapter checks:

```sh
python3 scripts/test_traex_adapter.py
python3 scripts/check_docs.py
```

The fake provider verifies complete first/resume argv (therefore native
permission/model defaults), literal metacharacters and source/preamble,
explicit model names, opt-in sandbox modes on first and resumed calls, rejection
of invalid sandbox values before launch, opt-in official ecosystem activation
on first and resumed calls, rejection of invalid ecosystem values, closed stdin,
chat/topic isolation, exact continuation across fresh adapter processes, private
marker permissions, and the failure matrix. It does not call Feishu or use
provider credentials.

On 2026-12-02, native macOS inspection reported
`traecli 0.201.6(internal edition)` and `Logged in using Trae`.
The `traecli` executable was a symlink to `traex`. A new synthetic workspace
under `work/` exercised first and exact-ID resumed calls with no permission,
model or authentication overrides. Both exited zero:

```json
{"type":"thread.started","thread_id":"<same synthetic UUID on both calls>"}
{"type":"item.completed","item":{"type":"error","message":"hooks.json has moved: ..."}}
{"type":"turn.started"}
{"type":"item.completed","item":{"type":"reasoning","text":"..."}}
{"type":"item.completed","item":{"type":"agent_message","text":"remembered plum-4821"}}
{"type":"turn.completed","usage":{"input_tokens":33228,"output_tokens":33}}
```

This is an abbreviated event projection, not a full transcript. The resumed
answer was `plum-4821`, confirming continuity of invented context. Both calls
emitted the pre-turn moved-hooks diagnostic; no hook migration was performed.
Only reasoning and agent-message items occurred during those turns: no tools,
user file reads/writes, historic chat access or Feishu sends were requested
or observed. The new adapter was also exercised against the installed CLI in
a separate synthetic workspace: first answer `stored apricot-7392`, resumed
answer `apricot-7392`, both exit zero, unchanged UUID, marker mode `0600`, and
no adapter transcript files. Native session persistence is expected. This evidence proves
local CLI continuation only, not live Slashie ingress, messaging, Linux/Windows
provider availability or send-as-user access.

An explicitly authorized macOS check with CLI `0.218.0` used the configured
route command and `TRAEX_SANDBOX=danger-full-access` in a new synthetic workspace.
Both first and exact-ID resumed calls exited zero and recorded the native
`danger-full-access` sandbox policy, with the default model and approval policy
unchanged. The resumed turn remembered the invented first-turn code and ran
only `lark-cli auth status --json --verify` as its diagnostic: the existing user
identity verified, its token was valid and the macOS Keychain key was available.
No Keychain downgrade, credential export or Feishu message send was performed.
This verifies local credential access, not message delivery.

A later authorized check on macOS with CLI `0.218.0` installed and enabled
`lark@trae-cloud` and used `TRAEX_ECOSYSTEM=1` in the actual configured route
command. Official plugin skills were absent from the base-config-only `exec`
invocation but present with the explicit feature override. A sequential identity
retry recovered an initial connector-credentials-changed diagnostic; the
successful live first call needed no retry. The effective identity was `user`,
with an empty local profile and `provided by env`. One labeled greeting was sent
to the operator's existing self-test source message. Send and readback both
returned `ok: true`; the returned message's chat, user sender, exact text and
`reply_to` matched the intended target. An exact-ID adapter resume independently
verified the same official identity and read back that reply without another
send. No credentials were exported and no bot fallback was used. This proves
configured local execution and ordinary-message reply delivery, not new
Slashie polling ingress, topic-group delivery or cross-platform acceptance.
