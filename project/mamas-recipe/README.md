# 《妈妈的菜谱》ShipVideo 项目包

状态：`v1 待确认`

本项目根据用户提供的 3 分钟母亲节公益广告方案整理，当前只完成文本与资产规划，未调用 APIMart，未生成图片或视频。

## 规格

- 项目 slug：`mamas-recipe`
- 成片比例：默认竖屏 `9:16`
- 预计总时长：`195 秒`，其中正片 `180 秒`，黑屏字幕 `15 秒`
- 视觉风格：影视写实、怀旧年代感、生活流、克制感人
- 声音风格：钢琴、大提琴、极少量二胡；三处关键静音点必须后期精确处理
- 字幕策略：视频段不自动烧录字幕；结尾黑屏白字由剪辑工程后期合成，保证文字准确

## 当前文件

- `script_v1.md`：人物、故事、台词、声音与执行禁忌
- `shotlist_v1.md`：25 个可生成片段，含镜头、动作、声音、台词、素材
- `01_characters_人物/characters_v1.md`：角色定妆与表演约束
- `03_materials_素材/assets_manifest_v1.md`：角色、场景、道具资产清单
- `03_materials_素材/image_prompts_v1.md`：后续 GPT-Image-2 参考图提示词

## 下一步

确认 `script_v1.md` 和 `shotlist_v1.md` 后，再生成 `video_manifest.json` 并执行 APIMart 图片、视频生成流程。

