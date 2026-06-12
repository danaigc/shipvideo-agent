# ShipVideo Workflow Reference

## Asset `@` References

Assets are referenced **inline**, at the exact point where they appear in the action — never as an upfront binding list. The opening line of a prompt carries only global policy and contains no `@`.

```text
❌ 错误（开头集中绑定清单）：
影视写实风格，竖屏9:16……绑定 @角色_苏晚 @场景_雨中咖啡店 @道具_拿铁纸杯。[00:00-00:02] 动作：苏晚把美式移开……

✅ 正确（在使用处自然内联）：
影视写实风格，竖屏9:16……[00:00-00:02] 场景：@场景_雨中咖啡店，雨夜暖光。镜头：手部极近景。动作：@角色_苏晚 把美式移开，换上@道具_拿铁纸杯。
```

## Prompt Template

```text
影视写实风格，竖屏 9:16，真实生活流，动作衔接自然。中文台词，无字幕，无背景音乐，仅保留环境音效和人物同期声。严格锁定主要角色的面部、身形、服装、声线与表演状态一致性。

时间：清晨/傍晚/夜晚。
光影：自然光/冷光/逆光/高反差。
氛围：克制、真实、压抑、温暖等。

入点：如承接上一段，写明承接@上一段尾帧的画面状态。

[00:00-00:04]
场景：@场景_地点（室内/室外，具体位置），时间、天气。
镜头：镜头类型、机位、运动方式。
动作：@角色_主角 的具体动作，写明用哪只手；涉及道具时内联引用（如 右手拿起@道具_物件）。
神态：表情和情绪变化。
视觉效果：节奏、光影、空间变化。
音效：环境声、道具声、电话声等。
台词：无台词，或写清说话人、语气和完整台词。说话人露脸时，动作里必须写「开口说出台词，口型与台词同步」；镜头不拍脸时标「画外」（如 台词：林母画外低声说：…）。
```

## Segment Length Selection

Seedance 2.0 supports `4-15s` generation. **Default every segment to the full `15s`** — a segment is the unit of generation, and fewer/longer segments mean fewer continuity-risky joins, fewer API calls, and more room for gestures, camera movement, and emotion to land:

```text
15s (default): pack 2-4 consecutive beats as internal timing blocks — entrance + reaction + decision, dialogue exchange + silent beat, a full setup-development-landing arc. A 90s film is typically 6×15s.
4-6s: deliberate insert, prop detail, quick reaction, transition shot only.
7-12s: only the final remainder after packing, or a beat that must stand alone for a hard scene change.
```

Do not split one continuous action into two segments, and do not pad a thin beat with filler just to reach 15s — merge it with adjacent beats instead. Split by emotional and physical beats first, then pack beats into 15-second segments; prefer changing shots inside one segment via timing blocks over cutting to a new segment.

For every segment, write:

```text
入点：first-frame state, including character position, prop state, camera position, and sound bed.
出点：final-frame state, including what is held for the next cut, whether the action is complete, and what the next segment should inherit.
转场：match action / eyeline / prop / sound bridge / light change / time cut / hard cut after held reaction.
```

The 出点 must be a held, stable state — never the middle of a motion. The next segment's 入点 continues strictly after it; adjacent segments must not both contain the full course of the same action. When the join truly continues one action, set `"chain_prev": true` on the later segment in `video_manifest.json` so the pipeline feeds the previous segment's real last frame in as the first reference image (chained segments generate serially).

## Precision Segment Prompt Template

Use this template for emotional or cinematic segments. The goal is to control not only what happens, but how the shot behaves internally and how it exits into the next segment.

```text
影视写实风格，竖屏9:16，具体风格和色彩策略。中文台词，无字幕，无背景音乐，仅保留环境音、道具声和人物同期声。严格锁定主要角色的面部、身形、服装、表演状态一致性；画面不得出现可读文字、校徽、品牌、横幅或无关标识。

入点：本段第一帧的角色位置、道具状态、光线、声音；承接上一段时写明承接@上一段尾帧。
出点：本段最后一帧要自然停在哪里，保留什么表情、动作、道具或声音给下一段。
转场：说明下一段如何接，例如视线匹配、动作匹配、道具匹配、声音桥、光线/天气转场、门开关、脚步延续或留白后硬切。

[00:00-00:03]
场景：@场景_地点（室内/室外，具体位置），时间、天气。
背景：前景/中景/远景里有什么，光影和环境如何服务情绪；不得与场景的室内外位置矛盾（人物在室内时写「门外冷雨透过玻璃虚化」，不要写「冷雨在他身后」）。
镜头：景别、机位、运动方式、焦点变化、主体关系。
动作：@角色_姓名 的一个主要动作，具体到哪只手、脚、身体方向；双人接触写明用哪只手、对方哪侧（近侧肩/远侧肩）、两人距离，先写靠近再写接触；涉及道具时内联引用并写明持物手（如 右手指尖停在@道具_物件 上，左手扶桌沿）。
表情/神态：一个情绪变化，避免夸张。
声音/音效：环境声、动作声、对白前后的声场变化。
台词：无台词，或“角色名轻声说：‘完整短句。’”。露脸说话时动作里写「开口说出台词，口型与台词同步」；不露脸时写“角色名画外说”。

[00:03-00:06]
场景：同一场景或明确转到新位置（转场景时内联 @场景_新地点）。
背景：环境如何变化，是否有雨、光、门、走廊、人群、虚化背景。
镜头：景别、机位、运动方式、焦点变化。
动作：一个推进行为，首次出场的角色/道具在此处用 @ 内联引用。
表情/神态：一个明确但克制的反应。
声音/音效：与动作同步的声音。
台词：无台词，或短对白。

[00:06-00:08]
场景：本段收束位置。
背景：留给下一段的视觉钩子。
镜头：反应特写、缓慢拉远、焦点转移、背影、手部或道具特写。
动作：一个反应、停顿、转身、看向某处或道具收束。
表情/神态：情绪落点。
声音/音效：环境声回落或为下段转场。
台词：无台词，或一句非常短的收束台词。
```

Keep the same fields for any duration and adapt the block lengths — the default segment is `15s` (see Longer Segment Templates for its block shape). Every block must still total exactly to the segment duration.

## Longer Segment Templates

The `13-15s` pattern is the default shape for story segments; the `10-12s` pattern fits the final remainder.

### 10-12s Scene

```text
[00:00-00:03] 建立空间和人物状态。
[00:03-00:07] 一个主要动作推进，不新增第二条复杂动作线。
[00:07-00:10/12] 反应、停顿、完成手势、镜头落点或转场钩子。
```

### 13-15s Scene

```text
[00:00-00:04] 建立空间、光线、声音和角色初始状态。
[00:04-00:08] 主动作开始，保持一个清楚的镜头意图。
[00:08-00:12] 动作结果或情绪变化，避免再加入新事件。
[00:12-00:15] 自然收尾：持住表情、道具、背影、门、雨声、脚步或光线变化，为下一段做桥。
```

Longer segments are not permission to add more plot. They are mainly for smoother motion, cleaner acting beats, and more natural exits.

## Quality-First Short Film Structure

When a user asks for a short duration such as 30 seconds but the story needs more room, produce one quality-first story structure plus a delivery-duration edit map:

```text
Quality-first story structure: 15s-packed segments, usually 60-90s.
S01 15s: situation, physical detail, and the character noticing the problem; lands on a held decision.
S02 15s: first interaction and completed gesture, then the consequence begins; ends after the handoff lands.
S03 15s: prop clue and slow emotional reaction, ending on a held reaction.
S04 15s: next-day return, hesitation at the door, final exchange begins.
S05 12s: pause before the answer and a stable open-ending image (final remainder).

30s delivery edit map:
S01 key 5-6s
S02 completed gesture 7-8s
S03 emotional clue 5-7s
S04-S05 final exchange 10-12s
```

Do not present the delivery edit map as a separate lower-quality version or complete replacement if it weakens motivation. State clearly what is sacrificed, such as the character noticing the problem or the silent hesitation before the return.

## Transition Review Checklist

Before generation, inspect the shot list and prompts:

- Does every segment have a planned `入点`, `出点`, and transition?
- Is every `出点` a held, stable state, and does the next `入点` continue strictly after it (no action appears in full on both sides of a cut)?
- Does any segment end before a hand finishes reaching, a person finishes turning, a line finishes, or a camera movement settles?
- Would merging adjacent segments produce a smoother result under `15s`?
- Does the next segment need `@上一段尾帧` because it continues position, action, expression, or prop state — and is `"chain_prev": true` set on that segment in the manifest?
- Does every timing block's `场景` state indoor/outdoor plus the concrete location, with no `背景` line contradicting it?
- Is every two-person contact staged (which hand, which side, distance, approach before contact) and every prop action assigned to a named hand?
- Does every macro/prop insert keep a spatial anchor (scene element or character's body in frame/blurred background) instead of floating free?
- Is the final `1-3s` of each segment a landing beat instead of a new action?
- Are sound bridges planned when rain, footsteps, crowd tone, doors, traffic, or music continue across the cut?

## Directory Outputs

- `01_characters_人物/characters_v1.md`: character bible and asset status
- `segment_prompts_v1.md`: production-ready segment prompts with timing blocks and per-block scene/background/camera/action/expression/sound/dialogue control
- `02_resources_资源/api_responses/`: all APIMart request, submit, status, and task JSON
- `02_resources_资源/api_responses/prompt_lint_qc_report.json`: static prompt lint report before API generation
- `02_resources_资源/api_responses/image_*_gemini_qc_*_request.json`: sanitized reference-image QC request record, without API keys or base64 image bytes
- `02_resources_资源/api_responses/image_*_gemini_qc_*_response.json`: reference-image QC response, parsed decision, issue list, and recommended action
- `02_resources_资源/api_responses/video_*_keyframe_qc_*_request.json`: optional sanitized extracted-keyframe QC request record, created only when video/keyframe QC is triggered
- `02_resources_资源/api_responses/video_*_keyframe_qc_*_response.json`: optional extracted-keyframe QC response and parsed decision
- `02_resources_资源/api_responses/video_*_gemini_qc_*_request.json`: optional Gemini video QC request record, without API keys or base64 video bytes
- `02_resources_资源/api_responses/video_*_gemini_qc_*_response.json`: optional Gemini video QC response, parsed decision, issue list, and prompt revision
- `03_materials_素材/character_refs/`: generated character images
- `03_materials_素材/reference_images/`: generated scenes and props
- `04_segments_片段/S##_v1.mp4`: downloaded video segments
- `04_segments_片段/rejected_qc/`: generated segment MP4s rejected by triggered Gemini video QC
- `05_edits_剪辑工程/audio/`: downloaded/generated BGM, voice tracks, and sound effects
- `02_resources_资源/kie_responses/`: KIE/Suno request, task, and detail JSON records without API keys
- `05_edits_剪辑工程/qc_keyframes/`: extracted frames used for optional keyframe QC
- `05_edits_剪辑工程/normalized_segments_v1/`: per-segment normalized edit media with reset PTS, CFR video, and padded/trimmed AAC audio
- `05_edits_剪辑工程/concat_v1.txt`: ffmpeg concat list
- `06_outputs_成片/<project>_v1_final.mp4`: final reencoded export
- `06_outputs_成片/<project>_v1_final_with_bgm.mp4`: optional BGM-mixed export

## Parallel Execution

The bundled pipeline runs independent work concurrently:

- Image references are generated in parallel before video generation starts.
- Static prompt lint runs before API generation and blocks only structural defects that are likely to waste generation.
- Reference images are sent to OpenRouter Gemini image QC before video generation starts.
- Video segments are generated in parallel after all referenced image URLs are available and accepted. Segments marked `"chain_prev": true` form serial chains (each waits for its predecessor's last frame); independent chains still run in parallel.
- By default, downloaded or reused video segments are not sent to Gemini QC; they proceed to local ffprobe, normalization, and concat.
- When video QC is triggered, covered segments go through optional keyframe QC, then full OpenRouter Gemini video QC before final concat.
- Segments rejected by triggered video QC are archived, prompt-revised, and regenerated up to the configured QC retry limit.
- Final concat always follows the `segments` order in `video_manifest.json`, not task completion order.
- Completed output files, completed task responses, submitted task IDs, and Gemini QC responses are reused on rerun when their image/video SHA256 matches.

## Video QC Triggers

Default automated Gemini QC scope is image assets only. Trigger video segment QC with the smallest sufficient scope:

```json
{
  "gemini_qc": {
    "enabled": true,
    "image_qc": true,
    "video_qc": false,
    "keyframe_qc": false
  },
  "segments": [
    {
      "id": "S03",
      "video_qc": true,
      "chain_prev": true,
      "prompt": "入点：承接@上一段尾帧……this risky continuity segment is reviewed by Gemini video QC and receives the previous segment's real last frame as its first reference image."
    }
  ]
}
```

Use global `"video_qc": true` or `--enable-video-qc` only when the whole video needs a release gate. Use segment-level `"video_qc": true` when only one scene has a visible continuity, transition, motion, dialogue, face/hand, readable-text, or publish-risk concern. Add `"keyframe_qc": true` or `--enable-keyframe-qc` when extracted frames can cheaply catch obvious defects before full MP4 upload.

Default workers:

```text
--image-workers 6
--video-workers 8
```

Set both with `--max-workers N`, or set workers to `1` for serial debugging/rate-limit recovery.

Gemini QC defaults:

```text
--gemini-qc-model google/gemini-2.5-pro
--gemini-qc-retries 2
--gemini-qc-timeout-seconds 180
--gemini-qc-max-video-mb 80
```

Layer-specific debugging flags:

```text
--skip-prompt-lint-qc
--skip-image-qc
--enable-video-qc
--skip-video-qc
--enable-keyframe-qc
--skip-keyframe-qc
```

Use `--enable-video-qc` only when the user, manifest, per-segment flag, or human review finding triggers segment review. Use `--skip-gemini-qc` only for debugging or when the user explicitly waives automated Gemini review, including image QC.

## Voice Consistency

Prompting for voice consistency is only a preview-level control. For publish-ready voice consistency:

1. Generate video with minimal or temporary dialogue audio.
2. Assign one fixed voice ID or voice asset per role.
3. Generate every line as separate audio: `audio/<role>/S##_line##.wav`.
4. Keep video environmental sound low under dialogue.
5. Replace/mix dialogue tracks in ffmpeg or an NLE.

## Quality Checks

Run these checks before delivery:

```bash
ffprobe -v error -show_entries format=duration,size -show_entries stream=codec_type,codec_name,width,height -of json output.mp4
find project/04_segments_片段 -name 'S*_v1.mp4' | sort
find project -path '*api_responses/image_*_gemini_qc_*_response.json' | sort
find project -path '*api_responses/video_*_keyframe_qc_*_response.json' | sort  # only when triggered
find project -path '*api_responses/video_*_gemini_qc_*_response.json' | sort    # only when triggered
find project/05_edits_剪辑工程/qc_keyframes -name '*.jpg' | sort                # only when triggered
find project/05_edits_剪辑工程/normalized_segments_v1 -name '*_normalized.mp4' | sort
ffmpeg -hide_banner -nostdin -v warning -i output.mp4 -f null -
```

Expected vertical output: `720x1280` or better, H.264 video, AAC audio, duration close to the shot list total. Every generated image should have a matching Gemini image QC response unless image QC was explicitly skipped. Video keyframe/full Gemini QC responses are expected only for segments where video QC was triggered.

For multi-segment videos, inspect audio/video duration drift:

```bash
ffprobe -v error -show_entries format=duration -show_entries stream=codec_type,start_time,duration -of json output.mp4
```

The final audio and video durations should generally differ by less than `0.05s`. If drift is larger or playback feels unsynchronized, rebuild the normalized concat files before regenerating any APIMart video tasks.

## BGM Checks

When using generated BGM:

```bash
ffprobe -v error -show_entries format=duration,size -show_entries stream=codec_type,codec_name,sample_rate,channels -of json project/05_edits_剪辑工程/audio/bgm.mp3
ffprobe -v error -show_entries format=duration,size -show_entries stream=codec_type,codec_name,width,height,sample_rate,channels -of json project/06_outputs_成片/final_with_bgm.mp4
ffmpeg -hide_banner -nostdin -v warning -i project/06_outputs_成片/final_with_bgm.mp4 -f null -
```

Generated BGM URLs may expire, so always download the audio file into the project before mixing or delivery.
