# yoyo videogen

Release: `v0.37.0` (2026-12-18). `yoyo videogen` makes video clips through
Muse Code's `video_generation` tool (Meta's Muse Video 2) or fal's queue API,
in the same shape as `imagegen`: one worker call in private scratch, yoyo-side
verification, the run ledger, `--background` / `yoyo wait`.

Done:
- Muse route: one-generate worker prompt; the job id is written to a watched
  file and recorded in the run's `videogen.json` while the render runs.
- `--resume RUN_ID` only runs status/download; auto moves to fal only when
  Muse failed before any job existed (no job id, no timeout, no kill).
- ffprobe verification: video stream, duration ±1.5 s, ratio within 3%,
  `has_audio` reported. A paid clip that misses is kept but exits 1.
- fal route (`--agent fal --model ID`): submit/poll/result/download, data-URI
  references, `--agent-arg KEY=JSON` input fields, key from `FAL_KEY` or a
  0600 `~/.config/yoyo/fal.env`, redacted everywhere. Tested only against a
  local mock server: no fal key yet.
- 9 new tests (fake Muse worker, mock fal server, ffmpeg-made fixtures).

Live proof: one Muse clip, 8 s 9:16 with one persona reference, took 68 s;
ffprobe 720x1280 h264 24 fps + AAC stereo 48 kHz, 8.000 s; audio mean
-30.8 dB, peak -11.5 dB. The job id was recorded about 50 s in, before the
render returned.

Open:
- First real fal run once the key exists; field names vary by model.
