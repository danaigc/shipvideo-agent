---
name: shipvideo-workflow
description: APIMart short-video production workflow for Codex. Use when the user asks to turn a story outline, script, screenplay, product idea, or short-video concept into a structured video project with characters, assets, GPT-Image-2 images, Seedance 2.0 video segments, retry handling, ffmpeg merging, or reusable project folders. Also use when the user mentions shipvideo, APIMart image/video generation, gpt-image-2, doubao-seedance-2.0, 秒级分镜, 竖屏短视频, or asks to generate and edit a 1-2 minute video.
---

# ShipVideo Workflow

## Core Rule

Create a separate project folder for each video under `project/` in the current workspace, using `project/<project-slug>/`. First produce a confirmable `v1` script and shot list from the user's outline. Do not generate images or videos until the script/shot list is approved, unless the user explicitly asks to execute an already approved plan.

Default to vertical `9:16`, 1-2 minutes, cinematic-realistic style, and APIMart:

- Images: `gpt-image-2`
- Video: `doubao-seedance-2.0` for image-reference generation, or `doubao-seedance-2.0-face` only when approved `asset://...` real-avatar assets are available
- Music/BGM: use original instrumental music when the film needs a unified emotional arc. Prefer KIE Suno API for generated BGM when `KIE_API_KEY` is available.
- Segment duration: `4-15` seconds
- Stuck task policy: retry any video task that is not complete after `20 minutes`
- Execution efficiency: generate independent image assets and video segments concurrently by default. Keep final concat ordered by the manifest segment order.
- Final sync policy: before final concat, normalize every segment to the manifest duration, `24fps`, `720x1280`, H.264, AAC `48kHz` stereo, and reset audio/video PTS to zero. Do not directly concat raw model MP4s; model outputs often contain small audio tail frames or timestamp differences that accumulate into uncomfortable sync drift.

Never put API keys in scripts, prompts, manifests, responses, or final answers. Read `APIMART_API_KEY`, `KIE_API_KEY`, and optional `KIE_CALLBACK_URL` from `.env` or the environment.

Do not put video-specific files at the repository root. Keep all project documents, API records, generated images, video segments, audio, edit intermediates, and final exports inside `project/<project-slug>/`.

## Project Structure

Create this structure under `project/` in the current working directory:

```text
project/
  project-slug/
    01_characters_人物/
    02_resources_资源/
    03_materials_素材/
    04_segments_片段/
    05_edits_剪辑工程/
    05_edits_剪辑工程/audio/
    06_outputs_成片/
    script_v1.md
    shotlist_v1.md
```

Store API request/response records under `02_resources_资源/api_responses/`. Store generated character, scene, and prop images under `03_materials_素材/`. Store segment MP4s under `04_segments_片段/`. Store final exports under `06_outputs_成片/`.
Store generated or licensed BGM and sound effects under `05_edits_剪辑工程/audio/`. Store KIE/Suno request and task records under `02_resources_资源/kie_responses/`.

## Script And Shot List

For the first script pass, write:

- Characters: role, age, look, emotional baseline, acting notes, asset needs
- Story: hook, conflict, turns, ending, what to avoid
- Dialogue: spoken lines plus explicit silent beats
- Shot list: `[00:00-00:08]` style timings, camera, action, expression, visual effect, sound, line
- Music plan: BGM role, instrumentation, emotion curve, silence points, ducking points, and whether music is generated, licensed, or supplied by the user
- Asset list: `@角色_姓名`, `@场景_名称`, `@道具_名称`, `@上一段尾帧`

Keep emotional films restrained unless the user asks otherwise. Prefer specific physical behavior over slogan-like dialogue.

## Prompt Rules

For every video segment prompt:

- Start with global style, ratio, subtitle policy, music policy, environment sound, and consistency requirements.
- Mark bound assets with `@` names.
- Include second-level timing blocks such as `[00:00-00:04]`.
- Ensure timing block totals equal the API `duration`.
- Include camera, action, expression, visual effect, sound, and line for every block.
- Write `无台词` for silent beats.
- For voice consistency, treat model-generated speech as preview quality. For publish-quality voice consistency, generate separate fixed voice tracks per role and replace dialogue audio in editing.

For BGM prompts:

- Generate instrumental music unless the user explicitly requests lyrics.
- Use original descriptions, not copyrighted song names or lyrics.
- Specify instruments, tempo, emotional curve, and negative tags.
- For emotional public-service films, prefer sparse piano/cello/ambient texture and preserve silence. Avoid vocals, choir, pop drums, heavy percussion, and melodramatic orchestration unless requested.

Detailed examples and manifest schema are in `references/workflow-reference.md`. Load it when drafting prompts or preparing a reusable manifest.

## Execution Workflow

1. Save `script_v1.md`, `shotlist_v1.md`, `assets_manifest_v1.md`, and `image_prompts_v1.md`.
2. Generate character, scene, and prop references with GPT-Image-2.
3. Build `video_manifest.json` from the shot list. Use the schema in `references/manifest-example.json`.
4. Run the bundled script. It generates image assets in parallel, then generates video segments in parallel, reusing existing task/output files when resuming:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json
```

Tune concurrency if needed:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --image-workers 6 --video-workers 8
```

Use `--max-workers N` to set both image and video workers together. Use `--image-workers 1 --video-workers 1` only when rate limits or debugging require serial execution.

5. Inspect generated segment files and final MP4 with `ffprobe`.
6. Inspect final sync: check that the final MP4 is vertical `720x1280`, H.264/AAC, and that audio/video stream durations differ by less than `0.05s`. If a concat still feels off, re-run the same command first; the pipeline reuses generated media and rebuilds normalized concat files without calling APIMart again.
7. If BGM is needed, generate or download the audio asset before final delivery, store it locally, mix it under dialogue/environment audio, and export a separate `*_with_bgm.mp4` unless the user asks to overwrite the main final.

The script uses `curl` for APIMart because it avoids gateway issues seen with some Python HTTP clients.

## Final Sync And Concat

Always treat APIMart video segments as source media, not final-ready edit media. The pipeline standardizes each segment under `05_edits_剪辑工程/normalized_segments_v1/` before concat:

- reset video PTS with `setpts=PTS-STARTPTS`
- reset audio PTS with `asetpts=PTS-STARTPTS`
- resample audio with `aresample=48000:async=1:first_pts=0`
- pad or trim audio to the segment duration from `video_manifest.json`
- pad or trim video to the same manifest duration, with `24fps` CFR
- concat normalized files in manifest order

This keeps shot boundaries stable and prevents tiny per-segment AAC/video duration differences from accumulating across a 20+ segment video.

## BGM And Sound Workflow

For films where emotional continuity matters, do not rely on the video model's per-segment music. Treat model-generated segment audio as environment/preview audio and create BGM in post-production.

Recommended flow:

1. Write `05_edits_剪辑工程/bgm_plan_v1.md` with instrumentation, tempo, silence points, dialogue ducking ranges, and negative tags.
2. If using KIE Suno, submit `POST https://api.kie.ai/api/v1/generate` with `instrumental: true`; poll `GET /api/v1/generate/record-info?taskId=...` until `SUCCESS`.
3. Download the returned `audioUrl` immediately into `05_edits_剪辑工程/audio/` because generated files may expire.
4. Mix BGM with ffmpeg, keeping original video audio and lowering BGM under dialogue. Preserve planned silence points by setting BGM volume to zero over those ranges.
5. Export a named variant such as `06_outputs_成片/<project>_v1_final_with_bgm.mp4` and run `ffprobe` plus a decode check before delivery.

For public release, confirm the generated or licensed music rights and platform terms before posting.

## Failure Handling

- If a video task fails or is cancelled, save the task response and resubmit the segment after checking prompt/assets.
- If a video task remains incomplete for more than 20 minutes, keep the old task record and submit a retry task.
- If a run is interrupted, rerun the same command. The pipeline reuses completed image/video outputs, completed task JSON, and submitted task IDs where available, then continues missing work.
- If voice or identity consistency is weak, create tighter character reference images, simplify the segment, or move dialogue to post-production voice tracks.
- If the final concat has playback issues, first rebuild normalized segment files and concat again. Only after that, reencode the final output to `720x1280`, H.264, AAC, `yuv420p`, `+faststart`.
