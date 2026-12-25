---
name: yoyo
description: Delegates work to another vendor's coding agent through the yoyo CLI — Codex, Claude, Pi, Cursor, Antigravity (agy), Grok, Muse Code (muse). Use for an independent second opinion, cross-vendor code review, best-of-n comparison, deep research, or a fresh-context loop over a long task.
---

# Yoyo

`yoyo` runs another vendor's agent CLI as a subprocess. **You are the orchestrator**: yoyo hands you one call at a time and you decide the next step from the last result. There is no canned pipeline to find.

Why bother: different vendors fail differently. Ask two and compare — **agreement is signal, disagreement is your work list.** Treat every answer as evidence to check, never as an oracle.

## Call it in the background

A delegate is a full agentic session. Real calls here take **4 minutes at the median and 13 at the 90th percentile**. If your own exec tool yields in tens of seconds, a foreground call will be killed and look like a hang.

So make this the default shape of every call:

```bash
run_id=$(yoyo ask codex --role review --read-only --cwd "$PWD" --background "Find bugs that block shipping. Cite file/line.")
yoyo wait "$run_id" --timeout 25    # 124 = still running, call wait again
                                    # 0   = done, output printed
                                    # else = real failure
```

`--background` detaches into its own session (ppid 1), so it survives your turn ending, your tool timing out, and the PTY teardown that kills processes spawned inside it. Repeat the short `wait` as many times as it takes. Raising your own tool timeout instead is the move that fails.

`--background` works on `ask`, `loop`, `research`, and `review`.

Full-access Codex and Claude asks keep a native session in the run ledger, without adding a named session. On a Yoyo deadline or fatal signal, `answer.txt` keeps the last complete message (Claude's flushed final result and Codex's final-message file take precedence). A timeout still fails with exit 124; the envelope, text output and `yoyo runs autopsy RUN_ID` print one `continue_command` you can paste. Background `wait` carries it too. Use `yoyo ask AGENT --cwd ORIGINAL_CWD --resume-run RUN_ID "Continue the interrupted task."`; the original agent/backend, cwd and full-access permissions must match. Do not combine it with `--session`, `--thread` or fan-out, or resume a running run. Read-only calls and internal fresh-context calls remain ephemeral. Claude gets SIGINT grace before TERM/KILL at a deadline or fatal Yoyo signal; `YOYO_INTERRUPT_GRACE` (10s) and `YOYO_TERMINATE_GRACE` (2s) override those positive finite clocks. SIGKILL cannot flush a journal.

### The two timeouts are not the same flag

`yoyo wait --timeout 25` bounds **your poll**. It is safe: 124 means still running, and you call it again. `yoyo ask --timeout N` bounds **the agent's entire task**, and at N seconds kills it mid-thought.

So do not pass `--timeout` or `--idle-timeout` to `ask`, `review`, or `research`. Their defaults sit deliberately far above any real call. In an earlier sample of this machine's run ledger, 145 of the 186 killed calls died on a hard `--timeout` a caller had typed — 300s, 180s, 600s, 900s, always a round number — and not one died on the default. Against a p90 call length of 13 minutes, a 5-minute budget is not a safety net, it is the failure.

`--background` does not protect you from this: the detached child inherits the `--timeout` you passed and dies on schedule, having captured nothing.

With no `--timeout` or `YOYO_TIMEOUT`, the four-hour default is a soft deadline: captured output within the last 30 minutes earns a one-hour extension, up to `YOYO_MAX_RUNTIME` (12 hours by default). Each extension is printed and recorded as `timeout_extensions`. Output shows activity, not progress. Buffered agents keep the hard default. Explicit budgets stay hard in foreground, background, reviews, research and loop iterations. Autopsy/audit name quiet soft deadlines and the absolute ceiling separately. `YOYO_SOFT_TIMEOUT`, `YOYO_SOFT_EXTENSION` and `YOYO_SOFT_ACTIVITY_WINDOW` override those seconds; use isolated state when testing short clocks.

If an outer contract genuinely forces a bound, put it above the p99 — 1800s or more — and never below it because the call "should be quick".

A call your harness cut off is **unavailable**, never *passed*. When you are unsure what happened to one, `yoyo runs autopsy` reconstructs the most recent run from recorded evidence — finished, failed, signal-killed, or still running.

## Agents

| Agent | Vendor | Reach for it when |
| --- | --- | --- |
| `codex` | OpenAI | Default reviewer and second opinion; also the strongest at browser and computer use |
| `claude` | Anthropic | Default worker for scoped edits |
| `pi` | Pi | Small, cheap, fast questions |
| `cursor` | Cursor | A worker on a different model family (needs `cursor-agent login`) |
| `grok` | xAI | A fourth vendor to break a tie; `--read-only` gives it read tools only, no shell, web, or MCP |
| `agy` | Google | Antigravity CLI; reuses its native Google login; `--read-only` is its plan mode with writes and unlisted shell commands auto-denied |
| `muse` | Meta | Muse Code; unattended sandboxed workers; `--read-only` exposes file reads/search only, excluding shell, writes, MCP, and subagents |

Each agent runs whatever model its own CLI is configured for. Check availability with `yoyo agents`, health with `yoyo doctor --live`.

**Pick a different vendor than the one that wrote the code.** A model is a soft judge of its own output, and Cursor running Grok is not independent of native Grok — for best-of-n they are one sample, not two.

`--model` forwards to any agent. Discover current choices with `yoyo models codex --json`, `yoyo models claude --json`, or `cursor-agent --list-models`. Use the same working directory as the task. These constraints still apply:

- **Default-first quality rule.** For complex, ambiguous, multi-file, architectural, security, or release work, omit `--model` and take the target CLI's configured default. Reach for a smaller tier only on bounded tasks that have an objective check. Never trade correctness or completeness for lower cost or latency.
- A `-fast` variant means **lower latency, not lower cost**.
- Cursor's `--read-only` is plan mode, not an OS sandbox. agy adds sandboxing. grok uses a tool allowlist with no shell, web, or MCP. Under agy read-only any shell command it has not allowlisted itself is denied, and a denied call ends the run with no answer, which yoyo reports as exit 1 — keep read-only agy asks to reads (a review of a diff in the prompt is fine), give it full access when the job needs a shell, and treat a one-line agy answer as no answer. Pair any Cursor write with a focused test and read the diff yourself.
- agy's own 5-minute print timeout is overridden by yoyo automatically; there is nothing to work around. Its prompt travels in argv, so a call with megabytes of `--file` context fails loudly on agy — send big context to codex, claude, or pi.
- One `ask` fan-out shares a single `--model` across its candidates. Use separate calls when the agents need different models.

## Use from any caller

Claude Code, Codex, Cursor, Antigravity, and Muse Code can all call the same yoyo commands through an allowed shell tool. The caller and target need not match. A read-only child does not grant its caller permission to launch processes.

1. Put `yoyo` and the target CLI on PATH; sign in through the target's own CLI. yoyo reuses that login and does not configure credentials.
2. Run `yoyo install-skill` after installing or updating yoyo, then restart the caller so it reloads skills. Cursor can discover the shared `~/.agents/skills` copy. Antigravity CLI gets `~/.gemini/antigravity-cli/skills`; its legacy `~/.gemini/config/skills` copy remains supported. Muse gets `$XDG_CONFIG_HOME/muse/skills` (default `~/.config/muse/skills`), including when foreign skill discovery is disabled.
3. Launch in the background, poll briefly, and verify the answer. Reviewers use `--read-only`; scoped workers use `--role worker` and full access, the default.

```bash
# Google delegation reuses Antigravity CLI's login.
run_id=$(yoyo ask agy --role review --read-only --cwd "$PWD" --background "Review this diff. Use reads only; cite file/line.")
yoyo wait "$run_id" --timeout 25
```

```bash
# Muse Code uses its existing native login; yoyo handles the regular prompt file.
run_id=$(yoyo ask muse --role review --read-only --cwd "$PWD" --background "Read the auth files and report verified bugs. Cite file/line.")
yoyo wait "$run_id" --timeout 25
```

Muse workers skip approval while keeping its default sandbox, which can block child agents or writes outside the workspace. Reviews use only native `read_file` and `search`; configured hooks remain outside the tool sandbox. Muse does not consume prompts from stdin, so yoyo stages a private regular file and removes it after the call. Use the background/poll recipe; `--session` is unsupported.

A poll exit of 124 means keep waiting; other nonzero exits require inspecting `yoyo runs show "$run_id" --json`. Missing login, exhausted quota, denied tools, and unavailable models are failures, not completed reviews. `agy` rejects yoyo's `--session`; omit it.

### Muse YOLO (explicit opt-in)

When Muse's sandbox blocks an authorized worker, diagnose the denial first. Require explicit user approval and an already-isolated environment before adding `--agent-arg=--yolo` to a worker call without `--read-only`. A temporary directory alone is not isolation. `--yolo` disables approvals and the sandbox and trusts the workspace for this run; `--disable-approval` alone keeps the sandbox.

```bash
# Only after approval, inside an isolated environment with trusted code.
run_id=$(yoyo ask muse --role worker --agent-arg=--yolo --cwd "$PWD" --background "Do the approved task and verify its artifacts.")
yoyo wait "$run_id" --timeout 25
```

If Muse is the outer caller, start it with `muse --yolo` under the same approval/isolation requirements, or request native one-command human approval. A child's YOLO flag cannot remove an outer caller's sandbox. Keep reviews read-only and ordinary workers sandboxed. Never enable YOLO automatically after a failure or persist an Unrestricted profile. Verify child results and artifacts independently; a completed parent turn does not prove its child succeeded. See [Muse permissions](https://dev.meta.ai/docs/muse-code/permissions).

## Choose a subscribed model

You already know the task and its context. Make the selection yourself; do not launch another model just to route it.

1. Honor the user's agent/model choice. Otherwise prefer their existing subscription. Read `yoyo models <agent> --json` once per provider in this task, then reuse the result. Refresh after a login/configuration change or a model-access error. Codex reports `account.type: chatgpt`; Claude reports `claude.ai` with `provider: firstParty` for its native subscription login. An API-key login is a different billing path. The catalog includes the same sanitized quota view as `yoyo quota`; extra-usage billing is not estimated.
2. Match the work to a model in that returned list. Bounded extraction, a small documented edit, or a test with a known expected result can use an inexpensive tier such as Codex Luna. Ordinary implementation with clear scope and focused tests can use Terra or Claude Sonnet. These are examples, not an allowlist: use the native descriptions and returned IDs, never a remembered ID absent from the catalog.
3. For uncertain requirements, security, releases, architectural changes, or broad debugging, retain the CLI's configured default unless the user chose another model. A short prompt is not evidence of a simple task. If discovery fails, keep the configured default and report that model availability was not checked.
4. Execute with the existing `--model` flag and verify the requested outcome. A process exit of zero is not an acceptance test. On a repeated verified failure, carry the failure evidence and existing state to a stronger available model; do not restart exploration or repeat the same prompt. Auth, quota, and missing-tool failures require fixing access, not a stronger model.
5. Keep one worker active for sequential work. Do not silently switch provider, start parallel candidates, add an API bill, or load a local model to save time. Cross-vendor review remains useful when independent judgment is the task.

Model discovery exchanges CLI metadata only, closes its child processes, and never sends a user turn. The CLI has no automatic model router: the calling agent makes the contextual choice and the command records the selected model.

## Optional local advice

For users who installed the optional local backend, use `yoyo advise --file evidence.json` when comparing suspected repeated unsuccessful approaches, classifying unfamiliar failure evidence, or checking overlapping review findings. Batch focused checks into one call; do not run it for every prompt or obvious errors. The model loads only for that batch. If unavailable, busy, or timed out, continue the existing workflow.

The input is `{"checks":[{"id":"unique-id","kind":"repeat|failure|duplicate","state":...}]}`. A repeat state has `previous` and `latest` strings containing approaches and observed results. A failure state is the error text. A duplicate state has `first` and `second` strings containing original findings with file/line and cause. Compare plausible pairs, retain both finding IDs and original review text, and treat `same` only as a suggested grouping. Limit input to 32 checks and 64 KiB; the helper abstains above 1,024 tokens per check.

Use only the filtered `choice` as a suggestion, never the raw `candidate` as a decision. Scores are not verified certainty. Inspect the evidence before changing an approach, repairing access, or grouping findings. Repetition advice cannot certify progress. No advice can authorize completion, stop a loop, erase evidence, change retry budgets, or override an explicit model choice. Full setup and examples are in `extras/README.md` in the recorded Yoyo checkout.

## The primitives

```bash
# One call. --role: opinion (default) | review | worker. --read-only for anything you didn't ask to edit.
yoyo ask codex --role review --read-only --cwd "$PWD" --background "..."

# Best-of-n: same prompt, several vendors in parallel, optional independent judge
yoyo ask codex,claude --cwd "$PWD" --background "Design the migration. Name the riskiest step." --judge grok

# Consensus review of the current git diff
yoyo review --cwd "$PWD" --background            # codex + claude, read-only, synthesized
yoyo review --stance unanimous                   # precision: only findings every reviewer raised
yoyo review --stance any                         # recall: every distinct finding, tagged with reviewer count

# Deep research: parallel perspectives → decision brief. Lenses are yours to define.
yoyo research --cwd "$PWD" --background "Should we move the engine to Rust?"

# Fresh-context loop: each iteration is a new session reading a small state file,
# so cost stays flat instead of compounding with session length.
yoyo loop claude --cwd "$PWD" --max-iter 20 --background "Work through TODO.md, one item per iteration."

# Shared thread: several vendors in one yoyo-owned conversation, one turn per ask.
yoyo thread create design --agents codex,claude --cwd "$PWD"
yoyo ask codex  --thread design --background "Propose the migration."
yoyo ask claude --thread design --background "Find the strongest flaw in codex's plan."
```

`yoyo quota [AGENT...] --json` reports Codex quota live without inference and Claude's latest observed stream event with its age (defaults: Codex and Claude). `yoyo models` includes the same view, reusing its Codex metadata pipe. Unknown/custom agents and unavailable metadata report unknown; Yoyo never ignores profile arguments to query another account. Rows contain only source/time/age, window percentages and resets, block state and a known overall reset. An explicit Codex allowance wins over a full window; Claude's ordinary status controls blocking, not overage status. Observed blocks expire at their known reset. A successful answer or earlier diagnostic mentioning a limit is not a quota failure: only a nonzero terminal usage-limit error records `failure_kind: "quota"` and any `quota_resets_at`, after timeout/signal precedence. Audit counts quota separately. Claude's sanitized observation is kept in `result.json` even after raw streams are removed. `quota --timeout` overrides its 20-second metadata deadline. Reporting alone does not change your agent or model choice.

Use `yoyo quota muse --json` for Muse Code's live `window` and `weekly` allowance without a model turn. In explicit fallback routing, either window at 100% or higher blocks Muse until its reset. A full window with no reset keeps Muse blocked.

Explicit routing: `yoyo ask AGENT --fallback OTHER[,OTHER]` skips known quota blocks and advances only after a terminal `failure_kind: "quota"`. Ordinary failures, temporary throttles, timeouts and signals stop. It renders stdin/files once, preserves `--read-only`, and forwards an explicit `--model` unchanged to every candidate. After an executed full-access quota failure, the next prompt starts with a warning that the working tree may hold partial changes. The final envelope names the answering agent and records each routing reason; intermediate answers are not emitted. Plain asks and dry runs never probe quota; background routing probes only after detach. `YOYO_QUOTA_TIMEOUT` overrides the default 20-second metadata deadline.

`yoyo ask @NAME` follows an optional user-owned `routes.json` beside the active `agents.json`: `{"NAME": [{"agent": "codex", "model": "YOUR_MODEL_ID"}, {"agent": "claude"}]}`. Models are optional and never substituted. Aliases reject `--model`, `--fallback` and `--agent-arg`; routing rejects fan-out/judges, sessions, run continuation, threads and `--raw`. Every candidate is validated before launch; a dry run shows the first candidate. Doctor, including `--live`, warns about alias models absent from the native catalog or unavailable for verification; Claude aliases and resolved IDs both count. `--strict` fails on these warnings; live JSON sends them to stderr. `YOYO_MODEL_PROBE_TIMEOUT` overrides the default 20-second catalog deadline. Yoyo ships no route/model table and does no catalog probes when no aliases are configured.

Composable on any call: `--skill <name>` injects a SKILL.md as guidance (a path works too, for a house-rules overlay); `--file` attaches context; `--session <name>` keeps one agent's named conversation across `ask` calls; `--thread <name>` shares one conversation across agents; `--json` gives a machine-readable envelope; `--raw` passes a leading `/command` through untouched.

Codex/Claude results and call journals record reported `tokens: {input, output, cached, total}` as integers or null, omitting the object when no usage is reported. Claude uses its final top-level result usage, including cache creation/read in input; this covers its main loop and excludes subagents. Codex cached input is already part of input. The latest completion snapshot wins; resumed Codex counts can include earlier thread usage. A historical Codex `tokens used` trailer provides a total only. No dollar estimates are stored. Interrupted calls retain flushed usage; missing usage stays unknown. `runs audit` reports token p50/p90 per agent and model with a reporting-call count, excluding unknown totals. Model grouping uses Claude's reported initialization model, then the caller's explicit model, otherwise `unknown`; it never infers a model from a catalog.

After saving a final call result, automatic retention removes only old `stdout.txt`/`stderr.txt` captures, at most once per UTC day. `YOYO_RETENTION_DAYS` defaults to 180; `0` disables it. Metadata, results, normalized answers, prompts, tokens, quota snapshots and audit history remain. Active PID/start identities are preserved even with a result present; malformed/ambiguous records and symlinked/nonregular captures are skipped. A persistent nonblocking `retention.lock` and separate `retention.json` day marker live under `YOYO_STATE_DIR`; marking precedes scanning, so a failed pass retries the next day. Invalid settings or maintenance errors never fail a completed call, and fatal-signal flushing does no maintenance. `runs prune` remains the explicit way to remove whole run directories.

A judged fan-out is blind: the judge sees shuffled letter labels, and the label → agent key comes back only to you (`judge_labels`). A delegate that calls yoyo itself is one level deeper; past `YOYO_MAX_DEPTH` (default 3) yoyo refuses to delegate — finish the task and return the answer instead.

No skill is injected by default. To add one to every non-raw delegation, set `YOYO_DEFAULT_SKILLS` to a comma-separated list of skill names.

## Orchestrate step by step

The power is in you sitting between small calls, not in one big command.

1. **Fan out** the genuinely uncertain question — `ask a,b` or `research`.
2. **Read the results yourself.** Agreement means move on. Disagreement is the work list.
3. **Settle each disagreement with the narrowest check available**: read the code, run the test, or ask a *different* vendor about the one contested claim — not the whole question again.
4. **Delegate the now-well-defined work** to a worker, then verify it yourself.
5. Repeat. Each step's shape comes from the last result.

Be the judge yourself when you hold the decision context; use `--judge` when you want an independent one. `--no-synthesis` on research returns raw perspectives for you to synthesize.

**You are the message bus.** Agents do not talk to each other directly, and that is the point — you filter, verify, and decide what crosses. Wire them together and you have an unsupervised loop, which is exactly where delegation drifts.

## Threads: invite another agent into the conversation

A thread keeps that rule while sparing you the copy-paste. yoyo records the conversation; each `yoyo ask AGENT --thread NAME` is one turn by one invited member, which sees a bounded copy of the earlier turns. Agent text never schedules a turn: you read, check, write what you verified with `yoyo thread note`, and choose who speaks next. Use a thread when one agent should answer another's claim, or for several turns with an agent that has no `--session`. For independent opinions, fan out instead, because a thread anchors each speaker on the last. `yoyo thread watch NAME --pane` gives the user a live view of the discussion. Recipe, turn numbering, permissions, live views, and failure handling: see the `yoyo-thread` skill.

## Write the prompt so the answer is checkable

- **Instruction first**, then the success criterion, the scope, and the exclusions. Attach the worktree with `--cwd` and let it be the source of truth.
- **Ask reviewers to falsify**: "find the strongest reason this is wrong" beats "review my plan".
- **Demand artifacts.** "Return the failing input, the patch, or the counterexample" beats a status report. Ask for the exact commands run and their output, and for file/line pointers — reviewing captured evidence beats re-verifying prose.
- **Name the return contract**: "return only when X holds and survives your own adversarial check; otherwise return the strongest verified partial result and its exact remaining gap."
- **Give a persistence budget.** Codex especially calibrates effort to the prompt: "keep working until the tests pass; do not stop because the first approach failed" produces materially deeper runs. Pair a generous budget with `--background`, rather than shortening the ask. The budget belongs in the prose; a `--timeout` is a kill, not a budget.
- **Enumerate the failure modes you want checked.** "Check for A, B, C" bites where "check your work" does not.
- **Replace adjectives with observables.** Point at an exemplar in the repo ("follow the pattern in `HotDogWidget.php`") instead of describing "clean".
- **Give a worker a check it can run** and ask it to iterate until the check passes. Otherwise "looks done" is its only stop signal.
- **Split big asks**: get the plan and file list first, read it, then send "implement your plan" with `--session`.

Share context instead of paying for it repeatedly: write a dense repo brief once (`yoyo ask claude --read-only "Write a brief: layout, conventions, commands, gotchas" > .yoyo/brief.md`) and pass it with `--file` to fan-outs, `--brief` to loops.

## Loops

`yoyo loop` runs a task as independent fresh-context iterations. Each one reads the state file (default `.yoyo/loop-state.md`), does one increment, and rewrites it. A comma-separated agent list rotates vendors across iterations.

It stops on `STATUS: DONE` in the state file, a `STOP` file, `--max-iter`, or `--max-fail` consecutive crashed iterations (which exits 1 — a human should look).

A loop is the one place a runtime bound earns its keep: `--timeout` bounds a single iteration, and without one a silent wedged iteration holds the whole run until the four-hour default soft deadline while `--max-fail` waits on a return that never comes. Set it well above a normal iteration — 1800s or more — never at one.

Three files shape a good loop, and each earns its place:

- `--queue tasks.md` — a `- [ ] item` checklist. Each iteration completes one item and checks it off, and DONE is rejected while any box is open. This is what makes a long task tractable.
- `--brief FILE` — shared repo knowledge injected read-only every iteration, so fresh contexts stop re-deriving it.
- `--spec FILE` — immutable constraints re-read every iteration, so the lossy state rewrite cannot drift the goal.

DONE is what the worker says it is. Read the diff before you believe it.

For work with an executable acceptance criterion, add `--verify 'COMMAND'`. Yoyo runs it in `--cwd` after DONE and after the queue passes. A failed check removes DONE and writes bounded failure evidence into the state file for the next iteration. `--max-fail` also bounds failed completion checks; with `--verify`, only verified completion exits zero. The check uses the caller's permissions and `--timeout`, so choose a focused test that is safe to repeat.

Use `--max-stall 3` to stop after three iterations leave both state and queue unchanged. It is off by default and reads only those files. This detects missing continuity updates, not semantic progress: rewording the state can evade it, and research without a state update can trigger it. On `state-unchanged` or repeated failed checks, inspect the state and captured evidence before escalating or changing the approach.

## Verify, then trust

1. Define the success criterion before delegating, and pick the narrowest role.
2. `--read-only` for reviews and untrusted input. It is enforced by the target's own sandbox — a strong default, not airtight.
3. Spot-check the artifacts yourself: diffs, tests, logs, live behavior. When two agents disagree, find the factual claim that settles it and look at it directly.
4. A reviewer reports findings; it never decides control flow on its own. Present delegated output as confirmed only after you confirmed it.
5. Workers do irreversible things — releases, credential changes, destructive git — only when the human asked for them.

## More

- `yoyo imagegen "<prompt>" --out file.png` — real raster images via Codex, falling back to Muse; see the `yoyo-imagegen` skill.
- `yoyo videogen "<prompt>" --out clip.mp4 [--image ref.png] [--duration 8] [--ratio 9:16]` — one clip via Muse Video 2, then Google Flow (`flowctl`, needs `--image`), then Replicate (`--agent replicate|flow|fal` pins one). Name refs `@Image1`…, quote spoken lines. Each run is a paid render: if it fails after printing a job id, run `yoyo videogen --resume RUN_ID`; never re-run the prompt.
- Images you cannot see (screenshots, error dialogs) — see the `yoyo-vision` skill.
- Video (YouTube, Loom, screen recordings) — see the `yoyo-watch` skill.
- `yoyo research` in depth — see the `yoyo-research` skill.
- Shared multi-agent conversations (`yoyo thread`) — see the `yoyo-thread` skill.
- `yoyo runs list` / `autopsy` / `prune`, `yoyo sessions`, `yoyo agents`, `yoyo skills`, `yoyo doctor --live`, `yoyo update`.
