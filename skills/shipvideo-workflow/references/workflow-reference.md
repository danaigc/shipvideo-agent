# ShipVideo Workflow Reference

## Prompt Template

```text
影视写实风格，竖屏 9:16，真实生活流，动作衔接自然。中文台词，无字幕，无背景音乐，仅保留环境音效和人物同期声。严格锁定 @角色_主角 的面部、身形、服装、声线与表演状态一致性。

@角色_主角：角色参考图或 asset://...，身份、年龄、服装、表演状态。
@场景_地点：场景参考图或图片 URL，空间、光影、天气、细节。
@道具_物件：道具参考图或图片 URL，出现方式。
@上一段尾帧：如承接上一段，使用上一任务返回尾帧作为首帧参考。

时间：清晨/傍晚/夜晚。
光影：自然光/冷光/逆光/高反差。
氛围：克制、真实、压抑、温暖等。

[00:00-00:04]
镜头：镜头类型、机位、运动方式。
动作：人物具体动作。
神态：表情和情绪变化。
视觉效果：节奏、光影、空间变化。
音效：环境声、道具声、电话声等。
台词：无台词，或写清说话人、语气和完整台词。
```

## Directory Outputs

- `01_characters_人物/characters_v1.md`: character bible and asset status
- `02_resources_资源/api_responses/`: all APIMart request, submit, status, and task JSON
- `03_materials_素材/character_refs/`: generated character images
- `03_materials_素材/reference_images/`: generated scenes and props
- `04_segments_片段/S##_v1.mp4`: downloaded video segments
- `05_edits_剪辑工程/audio/`: downloaded/generated BGM, voice tracks, and sound effects
- `02_resources_资源/kie_responses/`: KIE/Suno request, task, and detail JSON records without API keys
- `05_edits_剪辑工程/normalized_segments_v1/`: per-segment normalized edit media with reset PTS, CFR video, and padded/trimmed AAC audio
- `05_edits_剪辑工程/concat_v1.txt`: ffmpeg concat list
- `06_outputs_成片/<project>_v1_final.mp4`: final reencoded export
- `06_outputs_成片/<project>_v1_final_with_bgm.mp4`: optional BGM-mixed export

## Parallel Execution

The bundled pipeline runs independent work concurrently:

- Image references are generated in parallel before video generation starts.
- Video segments are generated in parallel after all referenced image URLs are available.
- Final concat always follows the `segments` order in `video_manifest.json`, not task completion order.
- Completed output files, completed task responses, and submitted task IDs are reused on rerun.

Default workers:

```text
--image-workers 6
--video-workers 8
```

Set both with `--max-workers N`, or set workers to `1` for serial debugging/rate-limit recovery.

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
find project/05_edits_剪辑工程/normalized_segments_v1 -name '*_normalized.mp4' | sort
ffmpeg -hide_banner -nostdin -v warning -i output.mp4 -f null -
```

Expected vertical output: `720x1280` or better, H.264 video, AAC audio, duration close to the shot list total.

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
