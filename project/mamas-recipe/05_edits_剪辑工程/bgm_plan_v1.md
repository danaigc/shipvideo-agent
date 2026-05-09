# 《妈妈的菜谱》BGM Plan v1

## 判断

当前视频的环境声和同期声能撑住生活流质感，但缺少一条统一情绪线。适合加入原创纯音乐 BGM，但不能铺满、不能煽情。

## BGM 策略

- 生成方式：KIE Suno API，纯音乐，无人声。
- 保存策略：生成后立刻下载到 `05_edits_剪辑工程/audio/`，不要依赖临时 URL。
- 主乐器：钢琴、大提琴、极少量二胡长音。
- 速度：约 `60 BPM`，慢、留白、克制。
- 禁止：人声、歌词、合唱、流行鼓组、强节拍、电子舞曲、弦乐齐奏、小提琴主旋律。

## 混音策略

- BGM 在全片低音量铺底，默认约 `-24dB` 到 `-18dB`。
- 对白/读信段自动降低到约 `-30dB` 到 `-26dB`。
- 三处静音点必须保留，BGM 直接静音：
  - `00:00-00:25`
  - `02:08-02:15`
  - `02:52-02:56`
- 结尾 `03:00-03:15` 使用 BGM 渐弱到近似无声。
- 原视频音频保留，BGM 作为第二层混入，不替换同期声。

## 推荐生成 Prompt

Instrumental cinematic score for a restrained Chinese Mother's Day public service film. Nostalgic rural warmth, time passing, waiting, and quiet reunion. Solo piano theme, warm low cello, very subtle erhu long tones only near the emotional return, sparse notes, 60 BPM, minimal arrangement, no vocals, no lyrics, no choir, no drums, no pop rhythm, no violin lead, no melodrama. The music should breathe, leave silence, and feel like memory, old letters, and home-cooked dinner.

