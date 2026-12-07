---
name: yoyo-imagegen
description: Generate real raster images — diagrams, explainer illustrations, mockups, posters — through yoyo imagegen. Use when a plan, README, or HTML report would land better with a visual, or when the user asks for an image, diagram, mockup, animated GIF, or SVG and needs format guidance.
---

# Yoyo Imagegen

`yoyo imagegen` delegates to an agent's own image tool, copies the result to `--out`, and reports its size. Two subscriptions can render, and neither needs an API key:

- **codex** — the built-in `image_gen` tool on the ChatGPT plan. Preferred: in a side-by-side it placed every requested label and arrow, and it honors exact `--size`.
- **muse** — Muse Code's `image_generation` tool on the Muse plan. The backup: faster and as good on photoreal scenes, but it misplaced diagram structure. Its tool takes no size or quality argument. yoyo states the aspect ratio in the prompt, but the result often keeps the tool's own 1920x1280 (a 1024x1024 request included) unless Muse's agent resizes it. Pin `--agent codex` when dimensions matter.

The default `--agent auto` tries codex, then muse. It skips an agent whose CLI is not installed or whose quota is spent, and falls through on any failed or unverified attempt, so an image arrives while either plan works. Each attempt gets the full `--timeout`; expect under a minute or two each.

```bash
yoyo imagegen "IMAGE PROMPT" --out diagram.png --size 1536x1024 --quality high          # auto: codex, then muse
yoyo imagegen "make the background white" --edit diagram.png --out diagram-v2.png
yoyo imagegen "PHOTO PROMPT" --out photo.png --agent muse --fallback codex           # photoreal: Muse first
yoyo imagegen "IMAGE PROMPT" --out icon.png --agent codex                            # pinned: no fallback
```

`--json` names the agent that drew the image in `agent`, and `routing` lists each step: `missing`, `blocked`, `quota`, `failed`, `unverified`, `generated`. When every agent fails, yoyo exits 2 with one line per attempt: report it, do not draw a substitute. `YOYO_IMAGEGEN_AGENTS=muse,codex` reorders auto on one machine. `--model` and `--agent-arg` are agent-specific, so they need a named `--agent`. Yoyo does not select or report the underlying image model; `--model` controls the agent model.

Yoyo verifies the artifact deterministically: the file exists, changed, carries correct magic bytes for its extension, and has a plausible size. A real image in the wrong format (Muse sometimes returns JPEG) is re-encoded with `sips` or ImageMagick, and the envelope reports `converted_from`. That rejects junk, a stale leftover, and a renamed SVG — but a matplotlib-drawn PNG would also pass. **Read the image yourself before embedding it.** Yoyo proves it is a real image; only you can tell whether it is the right one.

- `--out` is required: `.png`, `.jpg`, `.jpeg`, `.webp`, resolved against `--cwd`.
- `--size WIDTHxHEIGHT` — `1536x1024` for doc and plan images, `1024x1024` for icons, up to `3840x2160`.
- `--quality low` while iterating, `high` for the final.
- `--edit existing.png` keeps the layout stable across revisions.

### GIF and SVG output

`yoyo imagegen` cannot export `.gif` or `.svg`; it rejects those extensions. OpenAI's [Image API documentation](https://developers.openai.com/api/docs/guides/image-generation) describes animated GIF and SVG output with GPT Image 2.6 using `output_format: "gif"` or `"svg"` on the image generation endpoint. That is a separate API-key-backed workflow, not a yoyo or Codex built-in tool option. Do not promise animated GIF or SVG export through yoyo, rename a PNG to another format, or treat a static image as an animation. For an actual GIF, inspect the format and confirm it has multiple frames.

One or two refine-and-regenerate passes are normal. A third means the prompt is wrong — rewrite it instead of rerolling.

## Writing a prompt that works

Structure every prompt as **subject, style, composition, palette, text policy**. This recipe is what separates a usable explainer from generic AI art.

1. **Subject first, concretely.** Name every element and its relationship: "three boxes connected left to right by arrows, labeled PLAN, BUILD, REVIEW" beats "a workflow diagram".
2. **Pick one named style.** "Flat vector", "hand-drawn black marker on whiteboard", "isometric 3D", "blueprint schematic, white lines on blue". An unstated style is where the generic look comes from.
3. **State the background.** "Plain white background" for document embeds, "near-black" for posters.
4. **Keep rendered text short and quoted.** Five or fewer labels, three words or fewer each, each quoted in the prompt. End with "no other text" or stray words appear.
5. **Constrain the palette.** "Monochrome with one red accent" reads better in a document than open color.

Worked example:

```bash
yoyo imagegen "Hand-drawn flowchart in black marker on a plain white background, sketch style. Four rounded boxes left to right labeled 'SPEC', 'BUILD', 'GATE', 'REVIEW', connected by bold arrows. A small loop arrow returns from 'REVIEW' to 'SPEC'. One red accent circling 'GATE'. No other text." --out flow.png --size 1536x1024 --quality high
```

## Embedding in a document

Generate the visual instead of describing a flow, lifecycle, or architecture in prose. Save it beside the document (`--out assets/<doc-name>-flow.png`), reference it relatively with alt text, draft at `--quality low`, and regenerate at `high` once the composition is right.

Images explain; keep the load-bearing facts in text. When generation fails, report the failure and continue without the image — drawing a substitute in code is the one thing this skill forbids.
