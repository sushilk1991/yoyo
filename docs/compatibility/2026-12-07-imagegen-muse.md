# Imagegen through Muse, and auto routing — 2026-12-07

`yoyo imagegen` now renders through Muse Code's native `image_generation` tool as well as codex's `image_gen`, and the default `--agent auto` routes between them. This records the native contract, the comparison that set the order, and the live verification.

## Native contract

Tested Muse Code 1.4.25 (`1.4.25-R9361.1`) and codex-cli 0.174.0 on macOS arm64, with `MUSE_NO_AUTO_UPDATE=1`.

- Headless `muse exec` exposes `image_generation` with exactly two parameters, `prompt` (required) and `image_paths` (0–50 local paths; one or more makes it an edit or composition). There is no size, quality, or format argument. The schema was read back from a live run.
- The tool saves under `<workspace>/generated_images/` and returns the image to the model. It returned PNG for some prompts and JPEG for others, in the same session.
- Native output was 1920x1280 for a 3:2 request. In one portrait run Muse's agent resized the result to the requested 1024x1536 on its own; in others it kept 1920x1280. Exact pixels are agent-dependent; the aspect ratio held in every run.
- No API key was present. Generation draws on the signed-in Muse plan; `muse usage --json` reports its window and weekly allowance, which yoyo's existing quota probe reads.

## What changed in yoyo

- `--agent auto` (new default) tries `codex`, then `muse`. A candidate is skipped when its CLI is not on `PATH` or its quota probe says it is blocked, and the route moves on after any failed or unverified attempt. `--agent NAME --fallback A,B` builds an explicit route; a bare `--agent NAME` stays pinned. `YOYO_IMAGEGEN_AGENTS` reorders auto per machine.
- Muse runs in a private, resolved scratch workspace. yoyo copies an `--edit` reference in, verifies the result there, and publishes it to `--out` atomically, so `generated_images/` never lands in the caller's directory and the tool only reads workspace files.
- Verification re-encodes a real image saved under the wrong extension (`sips` on macOS for PNG/JPEG, ImageMagick otherwise) and reports `converted_from`. Freshness is checked first.
- The prompt is per vendor. Muse is told the tool's name, that it takes no size argument, and to use `image_paths` for edits. Every vendor gets the aspect ratio of `--size`.
- `yoyo-imagegen` installs when either `codex` or `muse` is present.

## Comparison that set the order

The same three prompts at `--size 1536x1024 --quality high`, each run once per agent through yoyo, judged by reading every output.

| Prompt | Codex | Muse |
| --- | --- | --- |
| Hand-drawn flowchart, four labeled boxes, a loop arrow, one red circle | Every arrow, label, and the loop exactly as asked | Labels right; missing BUILD→GATE arrow and spurious loops. The first attempt also failed verification: a JPEG copied to `.png` |
| Isometric architecture, five labeled blocks | Crisp, high-contrast labels and fitting icons | Correct order; faint rotated labels, stray diagonal lines on the cubes |
| Photoreal mug on a walnut desk | Good, slightly rendered look | More natural lens and bokeh |
| Wall time | 44–57 s | 32–42 s |

Codex leads because yoyo's imagegen exists for diagrams, explainers, and mockups, where label and layout fidelity decide usefulness. Muse is the faster backup and a reasonable first choice for photoreal work (`--agent muse --fallback codex`). Three prompts is a small sample; rerun it if either vendor's tool changes.

## Live verification

All runs used the working-tree `bin/yoyo` against the real CLIs.

| Run | Scenario | Result |
| --- | --- | --- |
| L1 | `--agent muse`, text poster, `1024x1536`, `.png` | Verified PNG, 71 s; "SHIP IT" rendered correctly; output directory held only the image |
| L2 | `--agent muse --edit fox.png`, `1024x1024` | Verified 1024x1024 PNG, 116 s; reference staged as `reference.png` inside the workspace; fox, pose, and style preserved; scratch removed |
| L3 | auto with `YOYO_AGENT_CODEX=false` (codex exits 1), `.jpg` | `routing`: codex `failed` → muse `generated`; verified JPEG, 33 s |
| L4 | auto default, `--background`, then `yoyo wait` | codex `generated`; verified 1024x1024 PNG; `routing` recorded in the run ledger |
| L5 | `--agent muse`, photoreal, `.png` | Muse's agent copied a 327 KB JPEG to `.png`; yoyo re-encoded it with `sips` and reported `converted_from: "jpeg"`; verified 1920x1280 PNG, 33 s |

Unit coverage: 14 `ImagegenRoutingTests` (fallback on unverified, failed, and unlaunchable attempts, missing-CLI and quota skips, pinned no-fallback, explicit `--fallback`, rejected flag combinations, dry-run route, background replay, Muse private workspace, aspect-ratio prompt, re-encoding with and without a converter, a stale wrong-format file not revived, a real `sips` round trip) plus updated skill-gate tests. Twelve of the first thirteen routing tests failed against v0.35.0's `bin/yoyo`; the pinned no-fallback test guards existing behavior. Full suite: 633 tests OK.

## Review

A cross-vendor `yoyo review --agents codex,muse` of the change: Codex reported no blocker or high defects. Muse found one high-severity gap: a candidate whose CLI is on `PATH` but fails to launch (a broken shim or interpreter) raised out of the attempt and ended the route instead of falling through. Reproduced with a bad-shebang agent ahead of a working one, fixed by recording the launch error as that candidate's `failed` step, and pinned with a regression test (also covering a raw `PermissionError`) that failed before the fix.

## Limits

- WebP re-encoding needs ImageMagick; `sips` cannot write WebP. Without a converter, a mismatched format fails the attempt, and auto moves to the next agent.
- Muse ignores `--quality`, and its exact pixel size depends on its agent. Pin `--agent codex` when exact dimensions matter.
- A quota probe adds a short native call (`codex app-server` or `muse usage --json`) before each routed attempt. It is skipped when `--agent-arg` selects another account.
