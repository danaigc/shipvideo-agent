---
name: shipvideo-workflow
description: APIMart short-video production workflow for Codex. Use when the user asks to turn a story outline, script, screenplay, product idea, or short-video concept into a structured video project with characters, assets, GPT-Image-2 images, Seedance 2.0 video segments, retry handling, ffmpeg merging, or reusable project folders. Also use when the user mentions shipvideo, APIMart image/video generation, gpt-image-2, doubao-seedance-2.0, 秒级分镜, 竖屏短视频, or asks to generate and edit a 1-2 minute video.
---

# ShipVideo Workflow

## Core Rule

Create a separate project folder for each video under `project/` in the current workspace, using `project/<project-slug>/`. First produce a confirmable `v1` script and shot list from the user's outline. Do not generate images or videos until the script/shot list is approved, unless the user explicitly asks to execute an already approved plan.

Derive the film's duration and visual style from the user's brief/outline; when the brief doesn't specify them, choose values that fit the story instead of falling back to a fixed default. Keep vertical `9:16` unless the user asks otherwise, and use APIMart:

- Images: `gpt-image-2`
- Video: `doubao-seedance-2.0` for image-reference generation, or `doubao-seedance-2.0-face` only when approved `asset://...` real-avatar assets are available
- Music/BGM: use original instrumental music when the film needs a unified emotional arc. Prefer KIE Suno API for generated BGM when `KIE_API_KEY` is available.
- Segment duration: `4-15` seconds, **defaulting to 15-second segments**. Plan beats so most segments fill the full 15s — one segment usually carries 2-4 beats via internal timing blocks, and a 90s film is typically 6×15s. Use a shorter segment only for a deliberate insert/quick-reaction shot (4-6s) or the final remainder after packing; never default story segments to 8s.
- Every story film is planned as a quality-first film. If the user asks for a very short duration but the story needs more room, keep the main v1 structure refined and include a delivery-duration edit map instead of flattening the story.
- Stuck task policy: retry any video task that is not complete after `20 minutes`
- Execution efficiency: generate independent image assets and video segments concurrently by default. Segments marked `"chain_prev": true` wait for their predecessor's last frame (serial within a chain; separate chains still run in parallel). Keep final concat ordered by the manifest segment order.
- Layered QC: by default, run local static prompt lint before generation and Gemini QC only for GPT-Image-2 reference images. Do not run Gemini QC on Seedance video segments unless the user, manifest, CLI flag, or a human review finding explicitly triggers it. Default model is `google/gemini-2.5-pro`.
- Retry discipline: do not blind-retry the same prompt. Classify each QC failure and apply a targeted fix: remove bad image references, simplify the prompt, shorten dialogue, switch to text-only, use a face-only crop, locally trim first-frame defects, or move speech to post voice before spending another video generation.
- Final sync policy: before final concat, normalize every segment to the manifest duration, `24fps`, `720x1280`, H.264, AAC `48kHz` stereo, and reset audio/video PTS to zero. Do not directly concat raw model MP4s; model outputs often contain small audio tail frames or timestamp differences that accumulate into uncomfortable sync drift.

Never put API keys in scripts, prompts, manifests, responses, or final answers. Read `APIMART_API_KEY`, `OPENROUTER_API_KEY`, `KIE_API_KEY`, and optional `KIE_CALLBACK_URL` from `.env` or the environment.

Do not put video-specific files at the repository root. Keep all project documents, API records, generated images, video segments, audio, edit intermediates, and final exports inside `project/<project-slug>/`.

## Quality-First Story Planning

When the user requests a short film with emotional, cinematic, romantic, family, public-service, or story-driven content, treat it as a quality-first film before optimizing for exact duration:

- Do not force the whole plot into 30 seconds if it makes the film feel rushed. It is acceptable for the 30-second cut to imply an unfinished relationship or leave story beats outside the edit.
- Build character motivation before the visible action. Show why a character helps, hesitates, apologizes, returns, or changes through specific physical behavior.
- Use concrete, filmable details: hands, props, weather, light, pauses, blocked movement, glances, breath, door handles, footsteps, small repeated objects.
- Keep dialogue sparse. Let silent beats carry emotion when a look, gesture, or prop can do the work.
- First split the story by emotional and physical beats, then **pack them into 15-second segments** — one segment usually carries 2-4 consecutive beats as internal timing blocks. Default every segment to 15s; drop below only for a deliberate insert shot or the final remainder, and never pad a thin beat with filler just to reach 15s.
- Every shot list must include a segment table with a reason for each duration, for example `S02 15s: notices, hesitates, decides, lands; packs a full setup-development-landing arc into one continuous take`.
- For very short requested durations, write one quality-first v1 story structure plus a delivery-duration edit map that lists which ranges survive and what emotional information is sacrificed. Do not describe the main structure and shorter edit as separate quality tiers; the delivery edit is only a shorter cut of the same quality-first plan.
- Avoid copying named directors or films in generation prompts. Translate references into executable traits such as soft natural light, restrained acting, rainy foreground occlusion, warm film grain, shallow depth of field, slow push-in, or quiet corridor ambience.

## Segment Length And Transitions

Default to full 15-second segments; one segment is the unit of generation, and fewer/longer segments mean fewer joins to break continuity:

- **Default to `15s`.** Pack 2-4 consecutive beats into one segment as internal timing blocks: entrance + reaction + decision, a full setup-development-landing arc, dialogue exchange + silent beat. A 90s film is typically 6×15s.
- Use `4-6s` only for deliberate inserts, object details, quick reactions, simple transition shots, or shots intended to be cut away quickly.
- Use `7-12s` only when the remaining duration after packing doesn't fill 15s, or a beat must stand alone for a hard scene change — not as the default scene size.
- Do not pad a thin beat with filler action just to reach 15s; merge it with adjacent beats instead, or make it a deliberate short insert.
- Prefer a longer single segment over splitting one continuous emotional action into two segments. Split only when the camera angle, location, time, or dramatic beat truly changes — and even then, prefer changing shots inside one 15s segment via timing blocks over cutting to a new segment.
- Every segment must include an explicit final landing beat. The last `1-3s` should hold a reaction, finish a gesture, settle on a prop, complete a camera move, or create a clean motivated transition.
- Avoid ending a segment mid-gesture, mid-sentence, mid-pan, mid-run, while a hand is still reaching, or before the viewer can read the emotional result of the action.
- Plan transitions in the shot list. For each segment, write `入点` and `出点`: what visual/audio state starts the segment and what state the next segment should inherit.
- Action handoff rule: every `出点` must describe a held, stable end state (e.g. `手僵在半空`, `背影占画面中心`), never the middle of a motion. The next segment's `入点` must continue from **after** that state. Two adjacent segments must never both contain the full course of the same action (e.g. one segment ends reaching for a dropped cloth and the next starts the pickup again) — that reads as a stutter at the cut.
- When the next segment directly continues the same action, position, prop, or emotional expression: either merge the two beats into one longer segment (when it fits in `15s`), or write `@上一段尾帧` in the later segment's 入点 **and** set `"chain_prev": true` on that segment in `video_manifest.json`. `chain_prev` makes the pipeline pass the previous segment's real last frame as the first reference image, so the model actually sees the state it must continue from; the plain `@上一段尾帧` text alone gives the model nothing to look at. Chained segments generate serially (each waits for its predecessor), so reserve `chain_prev` for joins where the action truly continues.
- When cutting between separate segments, use motivated bridges: matching action, eyeline match, prop match, sound bridge, light/weather change, door opening, footsteps continuing, or a held reaction that makes the cut feel intentional.
- If a model-generated segment has good content but an awkward first or last few frames, prefer local trim/pad/freeze-frame repair before regenerating. Re-run QC after repair.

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
    segment_prompts_v1.md
    assets_manifest_v1.md
    image_prompts_v1.md
    video_manifest.json
```

Store API request/response records under `02_resources_资源/api_responses/`. Store generated character, scene, and prop images under `03_materials_素材/`. Store segment MP4s under `04_segments_片段/`. Store final exports under `06_outputs_成片/`.
Store generated or licensed BGM and sound effects under `05_edits_剪辑工程/audio/`. Store KIE/Suno request and task records under `02_resources_资源/kie_responses/`.
Store Gemini QC request/response records under `02_resources_资源/api_responses/`; request records must omit base64 media bytes and API keys. Store rejected QC segment MP4s under `04_segments_片段/rejected_qc/` only when triggered video QC is enabled.
Store extracted video QC keyframes under `05_edits_剪辑工程/qc_keyframes/` only when keyframe/video QC is enabled.

## Script And Shot List

For the first script pass, write:

- Characters: role, age, look, emotional baseline, acting notes, asset needs
- Character motivation: what the character notices, wants, avoids, or decides before the obvious action
- Story: hook, conflict, turns, ending, what to avoid
- Dialogue: spoken lines plus explicit silent beats
- Shot list: `[00:00-00:12]` style timings, camera, action, expression, visual effect, sound, line, plus `入点` and `出点` for continuity
- Variable-length segment table: include each segment duration and duration reason, such as `S02 12s: notices, hesitates, decides; needs a full setup-development-landing beat`.
- Segment prompts: production-ready per-segment prompts, especially for approved or likely-to-run plans
- Music plan: BGM role, instrumentation, emotion curve, silence points, ducking points, and whether music is generated, licensed, or supplied by the user
- Asset list: `@角色_姓名`, `@场景_名称`, `@道具_名称`, `@上一段尾帧`
- Delivery-duration edit map: when requested duration is short, include ranges such as `S01 00:00-00:05`, `S03 00:00-00:08` and state what emotional context is sacrificed.

Keep emotional films restrained unless the user asks otherwise. Prefer specific physical behavior over slogan-like dialogue.

## Prompt Rules

For every video segment prompt:

- Start with global style, ratio, subtitle policy, music policy, environment sound, and consistency requirements. The opening line contains **no `@` mentions** — phrase consistency generically, e.g. `严格锁定主要角色的面部、身形、服装与表演状态一致性`.
- Reference assets **inline** with `@` at the exact point of use inside timing blocks or 入点/出点 lines, e.g. `动作：苏晚把美式移开，换上@道具_拿铁纸杯`、`场景：@场景_设计事务所夜，落地窗外城市夜景`.
- Never open a segment prompt with a standalone binding list such as `绑定 @角色_X @场景_Y @道具_Z` or `资产：@…`. That is the wrong usage; assets are mentioned where they naturally appear in the action.
- Every asset bound to the segment (manifest `image_refs`) must be `@`-mentioned at least once at its first natural appearance. If an asset cannot be mentioned naturally anywhere, reconsider whether it should be bound to this segment.
- `@上一段尾帧` belongs in the 入点 line (e.g. `入点：承接@上一段尾帧，林叙的背影仍在画面中`), not in any list.
- Default the segment duration to `15s` (pack 2-4 beats as timing blocks); use a shorter duration only for a deliberate insert or the final remainder.
- Build timing blocks from the chosen segment duration. Do not write an 8-second block pattern first and then compress, stretch, or stuff the scene into it.
- Include second-level timing blocks. Use clear 2-5 second blocks that match the segment duration, and reserve the final block for a landing/reaction/transition beat.
- Ensure timing block totals equal the API `duration`.
- Include, for every timing block: `场景`, `背景`, `镜头`, `动作`, `表情/神态`, `声音/音效`, and `台词`.
- In every timing block's `场景`, state indoor/outdoor plus the concrete location explicitly, e.g. `场景：@场景_咖啡馆雨夜（室内，吧台前）`. Never write only `同一空间`, `门口`, or other ambiguous phrasing — the video model regularly resolves those to the wrong side of a wall. Characters must not change location within a segment without a scripted, visible move.
- `背景` lines must not contradict the stated location. If a character stands inside, write `身后门外的冷雨透过玻璃虚化`, not `冷雨在他身后` — the latter reads as the character standing out in the rain.
- For two-person physical contact (touching a shoulder, taking a hand, an embrace), specify which hand, which side of the partner's body (近侧肩/远侧肩), and the distance/orientation between them. Write the approach before the contact, e.g. `动作：林叙上前半步贴近，右手轻搭在苏晚右肩`. Unspecified staging is how models produce awkward far-arm reaches across a full arm's length.
- When a character handles a prop, name the holding hand and the free hand's state, e.g. `右手持@道具_抹布单手擦拭，左手扶住桌沿`. Otherwise the model may animate both hands each performing the action independently.
- Macro/prop insert shots (a teardrop hitting the bar, a ring in a palm) must keep a spatial anchor: a recognizable piece of the scene or the character's body stays in frame or in the blurred background. Prefer a focus shift inside one continuous shot (`焦点从她颤抖的下颌下移到吧台上洇开的泪滴`) over hard-cutting to an isolated extreme close-up that floats free of the scene.
- Every spoken 台词 must be visually performed or explicitly off-screen. If the speaker's face is on camera in that block, write the speech act into 动作/表情 (e.g. `开口说出台词，口型与台词同步`) — a line that exists only in the 台词 field produces a closed-mouth shot with floating voice-over audio. If the camera excludes the speaker's face (hands/prop close-up, back to camera), mark the line as 画外 (e.g. `台词：林母画外低声说：…`) so the audio reads as intended voice-over.
- Never give the speaking character a mouth-blocking action (咬吸管、抿嘴、咬住下唇) in the same block as their line.
- Make camera instructions precise enough to control the shot: framing, camera position, movement, subject relationship, focus shift, and foreground/background treatment.
- Keep each timing block to one main action, one emotional change, and one camera idea. If a block needs more, split it or simplify it.
- Include `入点` and `出点` at the segment level when continuity matters. `入点` describes the first frame state; `出点` describes the final frame state and the intended next cut.
- Write `无台词` for silent beats.
- For text that must be readable on screen, prefer post-production overlays or local compositing. In image/video prompts, request blank notes, blank signs, blurred signs, or unreadable door plates to avoid garbled text.
- For emotional films, a full `15s` segment lets a beat set up, develop, and land naturally; short `6-8s` segments routinely cut the emotion off and double the number of continuity-risky joins.
- For voice consistency, treat model-generated speech as preview quality. For publish-quality voice consistency, generate separate fixed voice tracks per role and replace dialogue audio in editing.

For BGM prompts:

- Generate instrumental music unless the user explicitly requests lyrics.
- Use original descriptions, not copyrighted song names or lyrics.
- Specify instruments, tempo, emotional curve, and negative tags.
- For emotional public-service films, prefer sparse piano/cello/ambient texture and preserve silence. Avoid vocals, choir, pop drums, heavy percussion, and melodramatic orchestration unless requested.

Detailed examples and manifest schema are in `references/workflow-reference.md`. Load it when drafting prompts or preparing a reusable manifest.

## Execution Workflow

1. Save `script_v1.md`, `shotlist_v1.md`, `segment_prompts_v1.md`, `assets_manifest_v1.md`, and `image_prompts_v1.md`.
2. Build `video_manifest.json` from the shot list. Use the schema in `references/manifest-example.json`.
3. Run the bundled script. By default it performs static prompt lint, generates image assets, blocks on failed Gemini image QC, generates video segments, then normalizes and concats without Gemini video segment QC. It reuses existing task/output/QC files when resuming:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json
```

Tune concurrency if needed:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --image-workers 6 --video-workers 8
```

Use `--max-workers N` to set both image and video workers together. Use `--image-workers 1 --video-workers 1` only when rate limits or debugging require serial execution.

Enable triggered video segment QC only when the project meets the trigger requirements below:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --enable-video-qc --gemini-qc-retries 2 --gemini-qc-model google/gemini-2.5-pro
```

Run extracted-keyframe QC before full video QC only when a cheaper first-pass video check is useful:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --enable-video-qc --enable-keyframe-qc
```

Disable one QC layer when debugging or deliberately bypassing review:

```bash
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --skip-gemini-qc
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --skip-prompt-lint-qc
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --skip-image-qc
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --skip-video-qc
python3 ~/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py --project-dir /absolute/path/to/workspace/project/project-slug --manifest video_manifest.json --skip-keyframe-qc
```

4. Inspect generated segment files, image QC records, optional video QC records, optional keyframes, and final MP4 with `ffprobe`.
5. Inspect final sync: check that the final MP4 is vertical `720x1280`, H.264/AAC, and that audio/video stream durations differ by less than `0.05s`. If a concat still feels off, re-run the same command first; the pipeline reuses generated media and rebuilds normalized concat files without calling APIMart again.
6. If BGM is needed, generate or download the audio asset before final delivery, store it locally, mix it under dialogue/environment audio, and export a separate `*_with_bgm.mp4` unless the user asks to overwrite the main final.

The script uses `curl` for APIMart because it avoids gateway issues seen with some Python HTTP clients.

## Layered QC

Default QC order:

```text
script/shotlist
  -> prompt_lint_qc
  -> GPT-Image-2 reference images
  -> image_gemini_qc
  -> Seedance segment generation
  -> local ffprobe
  -> normalize + concat
```

Prompt lint blocks only structural defects that are likely to waste generation: invalid segment duration, missing or inconsistent timing blocks, timing gaps/overlaps, extremely dense dialogue, and unmanaged text/logo/brand risk. It records warnings such as moderately dense dialogue without blocking.

Image QC is a required gate before video generation unless disabled. It should fail reference images with split-screen/collage layouts, visible text/logo/brand marks, severe face/hand/body defects, prompt mismatch, or any image that will likely steer Seedance into the wrong layout. If image QC fails, do not submit video yet; regenerate the image, crop/use only a face reference, remove the image reference, or switch the segment to text-only generation.

Video segment QC is opt-in, not default. When enabled, keyframe QC extracts representative frames from each segment before full video upload. It is optimized to catch cheap, obvious failures: blank/warped first frame, split-screen, readable text, logo/brand artifacts, severe face/hand defects, and wrong before/after transition. If only the first few frames are defective and the rest is clean, prefer local trimming before spending another video generation.

Full video QC is the stricter optional segment gate. It checks motion, timing, dialogue/口型, continuity, unreasonable shots, publish risk, and whether the story beat survives.

## Video Segment QC Trigger Requirements

Do not run Gemini video/keyframe QC by default. Trigger it only when at least one of these is true:

- The user explicitly asks for video QC, segment review, publish-grade automated review, or regeneration based on segment defects.
- The run command includes `--enable-video-qc`, or the manifest sets `"gemini_qc": { "video_qc": true }`.
- A specific segment sets `"video_qc": true` or `"gemini_qc": true`.
- Human review notices a real problem that automated video QC can classify: abrupt ending, awkward transition, continuity mismatch, wrong character/action, warped face/hand/body, unreadable story beat, broken mouth movement, visible logo/text risk, or severe motion artifact.
- The output is intended as public-release, paid, brand, real-person, compliance-sensitive, or client-delivery material and the user has asked for a stricter release gate.

When video QC is triggered for only one or a few risky segments, prefer setting `video_qc: true` on those segments instead of enabling it globally. Use `--enable-keyframe-qc` or manifest `"keyframe_qc": true` only when extracted-frame review is useful before uploading full videos.

When drafting `video_manifest.json`, opt the high-risk segments into review up front: set `"video_qc": true` on every segment that has `chain_prev`/`@上一段尾帧` continuity, two-person physical contact, complex hand-prop work, or a location change inside the segment. Leave simple single-beat segments unreviewed to keep cost down.

Continuity QC should also check whether every segment starts and ends naturally:

- the first frame should match the planned `入点` or previous segment tail frame
- the final frame should match the planned `出点`
- gestures, camera moves, and dialogue must not be abruptly cut off
- sound should not jump unnaturally across segment boundaries
- transitions should feel motivated by action, eyeline, prop, sound, light, or time change

Manifest-level QC options:

```json
{
  "gemini_qc": {
    "enabled": true,
    "model": "google/gemini-2.5-pro",
    "retries": 2,
    "timeout_seconds": 180,
    "max_video_mb": 80,
    "prompt_lint": true,
    "image_qc": true,
    "video_qc": false,
    "keyframe_qc": false
  }
}
```

Set `"gemini_qc": false` on a specific image task to exempt it from image review. Set `"video_qc": true` or `"gemini_qc": true` on a specific segment to opt that segment into Gemini video review.

Set `"chain_prev": true` on a segment whose 入点 carries `@上一段尾帧`: the pipeline then waits for the previous segment, passes its real last frame as the first reference image, and rewrites the `@上一段尾帧` mention so the model knows the first reference image is the state to continue from. Segments without `chain_prev` keep generating concurrently.

## Triggered Gemini Segment QC

When video QC is triggered, each covered segment must pass full Gemini video QC before final concat. If keyframe QC is also enabled, keyframes must pass before the MP4 is uploaded for full review. The pipeline sends the MP4 to OpenRouter using `video_url` with a base64 data URL and asks Gemini to return strict JSON with:

- `pass`: whether the segment may enter the final edit
- `severity`: `pass`, `minor`, `major`, or `fatal`
- `issues`: continuity errors, unreasonable shots, prompt mismatches, technical defects, and publish/spread risks
- `publish_risks`: concise list of spread or release concerns
- `revised_prompt`: a complete replacement prompt when regeneration is needed

If `pass=false`, `severity` is `major/fatal`, or any issue has `must_regenerate=true`, the pipeline moves the rejected MP4 to `04_segments_片段/rejected_qc/`, records the QC JSON under `02_resources_资源/api_responses/`, updates the segment prompt, and submits a new APIMart video task. Default QC regeneration limit is `2`; set it with `--gemini-qc-retries N` or manifest `gemini_qc.retries`. Do not raise this above `3` unless the failure is clearly random service instability; after 3 content failures, change strategy instead of retrying.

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
- If QC reports `split_screen`, remove layout/reference images first; use pure text or one face-only reference. Do not keep regenerating with the same split reference.
- If QC reports `readable_text`, `logo_brand`, `车标`, `校徽`, or `包装文字`, replace the prop/scene with no-text alternatives before retrying.
- If QC reports `first_frame_defect` but the rest of the segment is acceptable, try a local `ffmpeg` trim of `0.2-0.5s` and re-run QC before regenerating.
- If QC reports missing or garbled dialogue, shorten the line first; for publish-quality dialogue, move speech to post-production voice tracks.
- If QC reports prompt mismatch from too many actions, reduce each 4-second block to one main action, one emotion, and one camera idea.
- If QC reports the film feels rushed, emotionally flat, or action-only, do not only regenerate. Rework the script/segment prompts to add motivation, silent reaction beats, prop continuity, and a quality-first timing structure with a shorter delivery edit map when needed.
- If QC or human review reports an abrupt ending or awkward transition, first extend that segment up to `10-15s` and add a final landing block. If the generated segment is otherwise good, locally trim/pad/freeze the boundary before regenerating.
- If two adjacent segments continue the same action, merge them into one longer segment when under `15s`, or add `@上一段尾帧` to the later segment's 入点 and set `"chain_prev": true` on it so the pipeline feeds the real tail frame forward.
- If a cut stutters because both segments contain the same action (a pickup, a turn, a reach), regenerate the later segment with `chain_prev: true` and an 入点 that starts strictly after the completed action, instead of regenerating both sides.
- If the final concat has playback issues, first rebuild normalized segment files and concat again. Only after that, reencode the final output to `720x1280`, H.264, AAC, `yuv420p`, `+faststart`.
