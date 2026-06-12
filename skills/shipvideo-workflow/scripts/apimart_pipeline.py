#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from http import client as http_client
from urllib import error as urllib_error
from urllib import request as urllib_request


MAX_TASK_SECONDS_DEFAULT = 20 * 60
TRANSIENT_HTTP_ATTEMPTS = 3
MAX_RETRIES_DEFAULT = 3
IMAGE_WORKERS_DEFAULT = 6
VIDEO_WORKERS_DEFAULT = 8
GEMINI_QC_MODEL_DEFAULT = "google/gemini-2.5-pro"
GEMINI_QC_RETRIES_DEFAULT = 2
GEMINI_QC_TIMEOUT_SECONDS_DEFAULT = 180
GEMINI_QC_MAX_VIDEO_MB_DEFAULT = 80.0
PROMPT_LINT_QC_DEFAULT = True
IMAGE_QC_DEFAULT = True
VIDEO_QC_DEFAULT = False
KEYFRAME_QC_DEFAULT = False
API_REQUEST_TIMEOUT_SECONDS_DEFAULT = 90
DOWNLOAD_TIMEOUT_SECONDS_DEFAULT = 600
# APIMart 媒体 URL 约 24h 过期，留 4h 余量；超龄走本地抽帧兜底
TAIL_FRAME_URL_TTL_SECONDS = 20 * 3600
LAST_FRAME_CACHE_NAME = "segment_last_frames.json"
PREV_TAIL_TOKEN = "@上一段尾帧"


class TaskEndedError(RuntimeError):
    pass


class PayloadMismatchError(RuntimeError):
    pass


def timestamp_id() -> str:
    return time.strftime("%Y%m%d_%H%M%S", time.localtime())


def task_error_message(data: dict) -> str:
    error_data = data.get("data", {}).get("error")
    if isinstance(error_data, dict):
        message = error_data.get("message")
        code = error_data.get("code")
        if message and code:
            return f"{code}: {message}"
        if message:
            return str(message)
        if code:
            return str(code)
    message = data.get("message") or data.get("error")
    return str(message) if message else ""


def collect_failed_tasks(response_dir: Path) -> list[dict]:
    failures = []
    for path in sorted(response_dir.glob("video_*_task.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        task_data = data.get("data", {})
        status = task_data.get("status")
        if status not in {"failed", "cancelled"}:
            continue
        failures.append(
            {
                "file": path.name,
                "task_id": task_data.get("task_id") or task_data.get("id"),
                "status": status,
                "progress": task_data.get("progress"),
                "error": task_data.get("error"),
                "message": task_error_message(data),
            }
        )
    return failures


def write_failure_report(project_dir: Path | None, exc: BaseException) -> Path | None:
    if project_dir is None:
        return None
    response_dir = project_dir / "02_resources_资源" / "api_responses"
    response_dir.mkdir(parents=True, exist_ok=True)
    path = response_dir / f"pipeline_failure_{timestamp_id()}.json"
    report = {
        "ok": False,
        "project_dir": str(project_dir),
        "error_type": type(exc).__name__,
        "message": str(exc),
        "failed_tasks": collect_failed_tasks(response_dir),
        "traceback": traceback.format_exception(type(exc), exc, exc.__traceback__),
    }
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PIPELINE_FAILURE={path}", file=sys.stderr, flush=True)
    return path


def project_dir_from_argv(argv: list[str]) -> Path | None:
    for index, value in enumerate(argv):
        if value == "--project-dir" and index + 1 < len(argv):
            return Path(argv[index + 1]).expanduser().resolve()
        if value.startswith("--project-dir="):
            return Path(value.split("=", 1)[1]).expanduser().resolve()
    return None


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def api_request(method: str, url: str, payload: dict | None = None) -> dict:
    token = os.environ.get("APIMART_API_KEY")
    if not token:
        raise RuntimeError("APIMART_API_KEY is missing")
    cmd = [
        "curl",
        "-sS",
        "--connect-timeout",
        "20",
        "--max-time",
        str(API_REQUEST_TIMEOUT_SECONDS_DEFAULT),
        "-w",
        "\nHTTP_STATUS:%{http_code}",
        "-X",
        method,
        url,
        "-H",
        f"Authorization: Bearer {token}",
    ]
    input_data = None
    if payload is not None:
        input_data = json.dumps(payload, ensure_ascii=False)
        cmd.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
    try:
        result = subprocess.run(
            cmd,
            text=True,
            input=input_data,
            capture_output=True,
            timeout=API_REQUEST_TIMEOUT_SECONDS_DEFAULT + 5,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"curl timed out after {API_REQUEST_TIMEOUT_SECONDS_DEFAULT}s for {url}") from exc
    if result.returncode != 0:
        raise RuntimeError(f"curl failed for {url}: {result.stderr}")
    body, marker, code_text = result.stdout.rpartition("\nHTTP_STATUS:")
    if not marker:
        raise RuntimeError(f"Missing HTTP status from {url}: {result.stdout[:1000]}")
    code = int(code_text.strip())
    if code >= 400:
        raise RuntimeError(f"HTTP {code} from {url}: {body[:2000]}")
    return json.loads(body)


def first_media_url(task_response: dict, media_key: str) -> str:
    items = task_response.get("data", {}).get("result", {}).get(media_key) or []
    if not items:
        raise KeyError(f"No result.{media_key} in task response")
    url = items[0].get("url") or items[0].get("video_url")
    if isinstance(url, list):
        return url[0]
    if isinstance(url, str):
        return url
    raise KeyError(f"No URL in result.{media_key}[0]")


def first_task_id(response: dict) -> str:
    data = response.get("data")
    if isinstance(data, list) and data:
        task_id = data[0].get("task_id") or data[0].get("id")
    elif isinstance(data, dict):
        task_id = data.get("task_id") or data.get("id")
    else:
        task_id = None
    if not isinstance(task_id, str) or not task_id:
        raise KeyError("No task id in response")
    return task_id


def download(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 下载是幂等的（-o 覆盖写），瞬时网络失败重试
    last_error: Exception | None = None
    for attempt in range(TRANSIENT_HTTP_ATTEMPTS):
        if attempt:
            time.sleep(5 * attempt)
            print(f"download: retry {attempt} after transient error: {last_error}", flush=True)
        try:
            result = subprocess.run(
                [
                    "curl",
                    "-sSL",
                    "--connect-timeout",
                    "20",
                    "--max-time",
                    str(DOWNLOAD_TIMEOUT_SECONDS_DEFAULT),
                    url,
                    "-o",
                    str(path),
                ],
                text=True,
                capture_output=True,
                timeout=DOWNLOAD_TIMEOUT_SECONDS_DEFAULT + 5,
            )
        except subprocess.TimeoutExpired as exc:
            last_error = TimeoutError(f"download timed out after {DOWNLOAD_TIMEOUT_SECONDS_DEFAULT}s for {url}")
            last_error.__cause__ = exc
            continue
        if result.returncode == 0:
            return
        last_error = RuntimeError(f"download failed for {url}: {result.stderr}")
    raise last_error


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def retry_suffix(retry: int | str) -> str:
    if isinstance(retry, str):
        return retry if retry.startswith("_") else f"_{retry}"
    return "" if retry == 0 else f"_retry{retry}"


def extract_message_content(response: dict) -> str:
    choices = response.get("choices") or []
    if not choices:
        raise KeyError("OpenRouter response has no choices")
    content = choices[0].get("message", {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    raise KeyError("OpenRouter response has no message content")


def parse_json_from_text(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("Gemini QC response did not contain a JSON object")


def mime_type_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".webp":
        return "image/webp"
    if suffix == ".png":
        return "image/png"
    if suffix == ".mp4":
        return "video/mp4"
    return "application/octet-stream"


def openrouter_multimodal_qc(content_items: list[dict], qc_config: dict) -> tuple[dict, str]:
    token = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_APIKEY")
    if not token:
        raise RuntimeError("OPENROUTER_API_KEY is missing; pass --skip-gemini-qc to bypass Gemini QC")
    payload = {
        "model": qc_config["model"],
        "temperature": 0.1,
        "messages": [{"role": "user", "content": content_items}],
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib_request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    # QC 请求是幂等的，瞬时网络错误（连接重置、响应截断、超时、429/5xx）重试而不是中断整条流水线
    last_error: Exception | None = None
    for attempt in range(TRANSIENT_HTTP_ATTEMPTS):
        if attempt:
            time.sleep(2**attempt)
            print(f"Gemini QC: retry {attempt} after transient error: {last_error}", flush=True)
        try:
            with urllib_request.urlopen(request, timeout=qc_config["timeout_seconds"]) as response:
                response_body = response.read().decode("utf-8")
            return json.loads(response_body), response_body
        except urllib_error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code not in {429, 500, 502, 503, 504}:
                raise RuntimeError(f"OpenRouter Gemini QC failed with HTTP {exc.code}: {body[:2000]}") from exc
            last_error = RuntimeError(f"HTTP {exc.code}: {body[:300]}")
        except (urllib_error.URLError, http_client.HTTPException, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
    raise RuntimeError(
        f"OpenRouter Gemini QC request failed after {TRANSIENT_HTTP_ATTEMPTS} attempts: {last_error}"
    ) from last_error


def seconds_from_mmss(value: str) -> float:
    minutes, seconds = value.split(":", 1)
    return int(minutes) * 60 + int(seconds)


def block_context_for_time(prompt: str, start: str, end: str) -> str:
    marker = f"[{start}-{end}]"
    idx = prompt.find(marker)
    if idx == -1:
        return ""
    next_match = re.search(r"\[\d{2}:\d{2}-\d{2}:\d{2}\]", prompt[idx + len(marker) :])
    if next_match:
        return prompt[idx : idx + len(marker) + next_match.start()]
    return prompt[idx:]


def count_speakable_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))


def lint_segment_prompt(segment: dict) -> dict:
    prompt = segment.get("prompt", "")
    duration = float(segment.get("duration", 0))
    issues = []
    if duration < 4 or duration > 15:
        issues.append(
            {
                "severity": "fatal",
                "type": "duration",
                "description": f"segment duration must be 4-15 seconds, got {duration}",
            }
        )
    blocks = re.findall(r"\[(\d{2}:\d{2})-(\d{2}:\d{2})\]", prompt)
    if not blocks:
        issues.append(
            {
                "severity": "major",
                "type": "timing",
                "description": "prompt has no [00:00-00:00] timing blocks",
            }
        )
    else:
        total = 0.0
        last_end = None
        for start, end in blocks:
            start_sec = seconds_from_mmss(start)
            end_sec = seconds_from_mmss(end)
            block_duration = end_sec - start_sec
            total += block_duration
            if block_duration <= 0:
                issues.append(
                    {
                        "severity": "fatal",
                        "type": "timing",
                        "description": f"timing block [{start}-{end}] is not positive",
                    }
                )
            if last_end is not None and abs(start_sec - last_end) > 0.25:
                issues.append(
                    {
                        "severity": "major",
                        "type": "timing",
                        "description": f"timing gap or overlap before [{start}-{end}]",
                    }
                )
            last_end = end_sec
            context = block_context_for_time(prompt, start, end)
            # 单行提示词里台词后面紧跟出点/下一字段，捕获须在字段标记处截断，否则密度虚高
            for line in re.findall(
                r"(?:台词|对白)[:：]\s*(.+?)(?=(?:出点|入点|转场|场景|背景|镜头|动作|神态|表情|声音|音效|视觉效果|台词|对白)[:：/]|\[\d{2}:\d{2}|\n|$)",
                context,
            ):
                line_text = re.sub(r"[“”\"'，。！？、,.!?…\s]", "", line)
                chars_per_second = count_speakable_chars(line_text) / max(0.1, block_duration)
                if chars_per_second > 7.0:
                    severity = "major" if chars_per_second > 11.0 else "minor"
                    issues.append(
                        {
                            "severity": severity,
                            "type": "dialogue_density",
                            "description": (
                                f"[{start}-{end}] dialogue is too dense "
                                f"({chars_per_second:.1f} chars/sec); consider shortening it or moving it to post voice"
                            ),
                        }
                    )
        if abs(total - duration) > 0.25:
            issues.append(
                {
                    "severity": "fatal",
                    "type": "timing",
                    "description": f"timing blocks total {total:.2f}s but segment duration is {duration:.2f}s",
                }
            )
    if len(segment.get("image_refs", [])) > 1 and re.search(r"过去|现在|对比|反差", prompt):
        issues.append(
            {
                "severity": "minor",
                "type": "reference_risk",
                "description": "multiple image_refs in a past/now contrast segment can induce split-screen or collage layouts",
            }
        )
    if re.search(r"字幕|标题|大字|文字|logo|标识|车标|校徽|品牌", prompt) and not re.search(
        r"无字幕|无可读|无文字|无品牌|无标识|不要|禁止|严禁|不得|不能", prompt
    ):
        issues.append(
            {
                "severity": "major",
                "type": "publish_risk",
                "description": "prompt mentions text/logo/brand elements without a clear ban; add no-readable-text/no-logo constraints",
            }
        )
    blocking = any(issue["severity"] in {"major", "fatal"} for issue in issues)
    return {
        "pass": not blocking,
        "severity": "major" if blocking else ("minor" if issues else "pass"),
        "summary": "prompt lint passed" if not blocking else "prompt lint found blocking issues",
        "issues": issues,
    }


def run_prompt_lint_qc(segments: list[dict], response_dir: Path, qc_config: dict) -> None:
    if not qc_config["prompt_lint_enabled"]:
        return
    records = []
    blocking = []
    for segment in segments:
        result = lint_segment_prompt(segment)
        records.append({"segment_id": segment.get("id"), **result})
        if not result["pass"]:
            blocking.append((segment.get("id"), result))
    path = response_dir / "prompt_lint_qc_report.json"
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    if blocking:
        lines = []
        for segment_id, result in blocking:
            descriptions = "; ".join(issue["description"] for issue in result.get("issues", []))
            lines.append(f"{segment_id}: {descriptions}")
        raise RuntimeError("prompt lint QC blocked video generation:\n" + "\n".join(lines))
    print(f"prompt lint QC: passed {len(segments)} segment(s)", flush=True)


def build_gemini_qc_prompt(segment: dict, has_tail_frame: bool = False) -> str:
    duration = segment.get("duration")
    tail_frame_note = (
        "\n随附图片是上一段结尾的定格帧：本片段第一帧应从该画面的人物位置、服装、光线状态自然延续，"
        "且不得完整重复该画面之前已完成的动作。\n"
        if has_tail_frame
        else ""
    )
    return f"""你是短视频逐段质检导演。请完整观看这个视频片段，并判断它是否可以进入最终剪辑。

片段 ID：{segment.get("id")}
目标时长：{duration} 秒
原始生成提示词：
{segment.get("prompt", "")}
{tail_frame_note}
重点检查：
1. 穿帮：人物身份、脸型、服装、道具、场景、光线、天气、时间线、上一段衔接是否不一致；是否完整重复了上一段已完成的动作（会在剪辑点形成动作回跳）。
2. 空间与站位：人物所处的室内/室外位置必须与提示词一致（例如提示词写室内咖啡馆、画面却把人物放在街道上，即为不通过）；双人接触时用哪只手、搭哪侧肩、两人距离是否自然；持物动作是否合理（不允许两只手各自执行同一动作、道具悬空、凭空出现或消失）。
3. 不合理镜头：动作物理不成立、手指/脸部/身体畸变、口型和台词明显错位、镜头跳切、构图遮挡、画幅错误、字幕误入、画面空白或低质。
4. 传播/发布风险：容易被认为低质、误导、危险示范、过度血腥恐怖、侵权品牌/版权痕迹、隐私暴露、价值表达跑偏，或不利于传播的明显观感问题。
5. 与提示词和秒级节奏是否一致，是否保留竖屏 9:16 和镜头意图。
不要因为轻微运镜差异、非关键动作顺序差异、1.5 秒以内且不影响理解的时间偏差、短暂转场叠化、或表演方式不同于提示词而判定失败。只有当偏差造成剧情不可读、反差关系被破坏、明显低质、穿帮或发布风险时才要求重生。

只返回 JSON，不要返回 Markdown。格式：
{{
  "pass": true,
  "severity": "pass|minor|major|fatal",
  "summary": "一句话结论",
  "issues": [
    {{
      "type": "continuity|spatial_staging|unreasonable_shot|publish_risk|prompt_mismatch|technical",
      "time": "00:00-00:00",
      "description": "具体问题",
      "fix": "重生时应如何修正",
      "must_regenerate": true
    }}
  ],
  "publish_risks": ["如无则为空数组"],
  "revised_prompt": "如果 pass=false，给出可直接用于重新生成的完整中文视频提示词；必须保持原目标时长和秒级时间段总长一致。不要在画面中出现质检说明。"
}}

判定规则：明显穿帮、空间/站位与提示词不符、不合理镜头、传播/发布风险、画面分屏/画中画误生成、可识别品牌或版权痕迹、严重口型错位、主剧情缺失、或 must_regenerate=true 时 pass 必须为 false。只有轻微且不影响最终成片理解和传播的问题应标为 minor 并允许 pass=true。"""


def openrouter_video_qc(
    video_path: Path,
    segment: dict,
    qc_config: dict,
    tail_frame_url: str | None = None,
) -> tuple[dict, str]:
    video_base64 = base64.b64encode(video_path.read_bytes()).decode("utf-8")
    text_prompt = build_gemini_qc_prompt(segment, has_tail_frame=bool(tail_frame_url))
    content: list[dict] = [{"type": "text", "text": text_prompt}]
    if tail_frame_url:
        # 既支持 data URI 也支持远程 URL，让 Gemini 真正能核对上一段衔接
        content.append({"type": "image_url", "image_url": {"url": tail_frame_url}})
    content.append({"type": "video_url", "video_url": {"url": f"data:video/mp4;base64,{video_base64}"}})
    raw_response, _ = openrouter_multimodal_qc(content, qc_config)
    return raw_response, text_prompt


def build_gemini_image_qc_prompt(task: dict) -> str:
    return f"""你是短视频参考图质检导演。请检查这张图片是否适合交给 Seedance 作为视频生成参考图。

图片 ID：{task.get("id")}
图片生成提示词：
{task.get("prompt", "")}

重点检查：
1. 是否是分屏、上下/左右对照、画中画、拼贴、多格漫画、海报模板。如果是，通常不适合用作单段视频参考。
2. 是否有人脸、手部、身体、比例、眼睛、牙齿等明显畸变。
3. 是否出现可读文字、字幕、logo、品牌、校徽、车标、车牌、真实机构标志、包装文字。
4. 场景、人物、时代、服装、构图是否和图片提示词一致。
5. 是否可能误导视频模型生成错误布局、错误身份、错误道具或发布风险。

只返回 JSON，不要返回 Markdown。格式：
{{
  "pass": true,
  "severity": "pass|minor|major|fatal",
  "summary": "一句话结论",
  "issues": [
    {{
      "type": "split_screen|face_hand_defect|readable_text|logo_brand|prompt_mismatch|publish_risk|technical",
      "description": "具体问题",
      "fix": "重新生成图片或视频提示词时应如何修正",
      "must_regenerate": true
    }}
  ],
  "recommended_action": "accept|regenerate_image|use_text_only|use_face_crop_only|manual_review",
  "revised_image_prompt": "如果需要重生，给出完整替代图片提示词；否则为空字符串"
}}

判定规则：分屏/拼贴/画中画、可读文字/logo/品牌、严重脸手畸变、主题错位、或 must_regenerate=true 时 pass 必须为 false。"""


def run_image_gemini_qc(task: dict, image_path: Path, response_dir: Path, project_dir: Path, qc_config: dict) -> tuple[bool, dict]:
    image_hash = sha256_file(image_path)
    cached_path = response_dir / f"image_{task['id']}_gemini_qc_{image_hash[:12]}_response.json"
    if cached_path.exists():
        data = json.loads(cached_path.read_text(encoding="utf-8"))
        parsed = data.get("parsed") or {}
        accepted = bool(data.get("accepted"))
        print(f"image {task['id']}: reuse Gemini QC {cached_path.name} accepted={accepted}", flush=True)
        return accepted, parsed
    prompt = build_gemini_image_qc_prompt(task)
    image_base64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")
    mime_type = mime_type_for_path(image_path)
    raw_response, _ = openrouter_multimodal_qc(
        [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_base64}"}},
        ],
        qc_config,
    )
    content = extract_message_content(raw_response)
    parsed = parse_json_from_text(content)
    accepted = qc_accepts(parsed)
    request_path = response_dir / f"image_{task['id']}_gemini_qc_{image_hash[:12]}_request.json"
    request_path.write_text(
        json.dumps(
            {
                "model": qc_config["model"],
                "image_id": task["id"],
                "image_path": str(image_path.relative_to(project_dir)),
                "image_sha256": image_hash,
                "review_prompt": prompt,
                "base64_image_omitted": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    cached_path.write_text(
        json.dumps(
            {
                "model": qc_config["model"],
                "image_id": task["id"],
                "image_path": str(image_path.relative_to(project_dir)),
                "image_sha256": image_hash,
                "content": content,
                "parsed": parsed,
                "accepted": accepted,
                "raw_response": raw_response,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"image {task['id']}: Gemini QC accepted={accepted} severity={parsed.get('severity')}", flush=True)
    return accepted, parsed


def run_image_qc_for_manifest(manifest: dict, response_dir: Path, project_dir: Path, qc_config: dict) -> None:
    if not qc_config["enabled"] or not qc_config["image_qc_enabled"]:
        return
    failures = []
    for task in manifest.get("image_tasks", []):
        if task.get("gemini_qc") is False:
            continue
        output = project_dir / task["output"]
        if not output.exists() or output.stat().st_size <= 1024:
            continue
        accepted, parsed = run_image_gemini_qc(task, output, response_dir, project_dir, qc_config)
        if not accepted:
            failures.append((task["id"], parsed))
    if failures:
        lines = []
        for image_id, parsed in failures:
            action = parsed.get("recommended_action") or "manual_review"
            summary = parsed.get("summary") or "Gemini image QC failed"
            lines.append(f"{image_id}: {summary} action={action}")
        raise RuntimeError("image Gemini QC blocked video generation:\n" + "\n".join(lines))


def extract_keyframes(video_path: Path, project_dir: Path, segment_id: str) -> list[Path]:
    duration = probe_duration(video_path)
    video_hash = sha256_file(video_path)[:12]
    keyframe_dir = project_dir / "05_edits_剪辑工程" / "qc_keyframes" / segment_id
    keyframe_dir.mkdir(parents=True, exist_ok=True)
    candidates = [0.1, 1.0, max(0.1, duration / 2 - 0.15), min(duration - 0.1, duration / 2 + 0.15), max(0.1, duration - 0.25)]
    times = []
    for value in candidates:
        value = round(max(0.0, min(duration - 0.05, value)), 3)
        if value not in times:
            times.append(value)
    paths = []
    for index, timestamp in enumerate(times, start=1):
        output = keyframe_dir / f"{video_path.stem}_{video_hash}_{index:02d}_{timestamp:.3f}.jpg"
        if not output.exists() or output.stat().st_size <= 1024:
            cmd = [
                "ffmpeg",
                "-y",
                "-nostdin",
                "-ss",
                f"{timestamp:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output),
            ]
            result = subprocess.run(cmd, text=True, capture_output=True)
            if result.returncode != 0:
                raise RuntimeError(result.stderr)
        paths.append(output)
    return paths


def build_gemini_keyframe_qc_prompt(segment: dict) -> str:
    return f"""你是短视频关键帧质检导演。以下图片按时间顺序来自同一个视频片段的首帧、早期帧、转场附近帧和末帧。请先用关键帧判断是否存在明显到应该重生或本地修复的问题。

片段 ID：{segment.get("id")}
目标时长：{segment.get("duration")} 秒
原始生成提示词：
{segment.get("prompt", "")}

重点检查：首帧脸崩或空白、分屏/画中画/拼贴、可读文字/logo/品牌、脸手身体畸变、场景与提示词严重不符、转场后时代/身份错乱、构图无法发布。

只返回 JSON，不要返回 Markdown。格式：
{{
  "pass": true,
  "severity": "pass|minor|major|fatal",
  "summary": "一句话结论",
  "issues": [
    {{
      "type": "first_frame_defect|split_screen|readable_text|logo_brand|face_hand_defect|prompt_mismatch|publish_risk|technical",
      "time": "keyframe 1|keyframe 2|unknown",
      "description": "具体问题",
      "fix": "如何修正；如果只需裁掉开头，请明确 suggested_local_trim_seconds",
      "must_regenerate": true
    }}
  ],
  "suggested_local_trim_seconds": 0.0,
  "publish_risks": [],
  "revised_prompt": "如果需要重生，给出完整替代视频提示词；否则为空字符串"
}}

判定规则：明显低质、首帧严重畸变、分屏/画中画误生成、可读文字/logo、主剧情不可读或 must_regenerate=true 时 pass 必须为 false。轻微表演差异允许 pass=true。"""


def run_keyframe_gemini_qc(
    segment: dict,
    video_path: Path,
    response_dir: Path,
    project_dir: Path,
    qc_config: dict,
    attempt: int | str,
) -> tuple[bool, dict]:
    keyframe_requested = qc_config["keyframe_qc_enabled"] or segment.get("keyframe_qc") is True
    if not qc_config["enabled"] or not keyframe_requested or segment.get("keyframe_qc") is False:
        return True, {"pass": True, "summary": "keyframe QC skipped"}
    video_hash = sha256_file(video_path)
    suffix = retry_suffix(attempt)
    response_path = response_dir / f"video_{segment['id']}{suffix}_keyframe_qc_{video_hash[:12]}_response.json"
    if response_path.exists():
        data = json.loads(response_path.read_text(encoding="utf-8"))
        parsed = data.get("parsed") or {}
        accepted = bool(data.get("accepted"))
        print(f"video {segment['id']}: reuse keyframe QC {response_path.name} accepted={accepted}", flush=True)
        return accepted, parsed
    keyframes = extract_keyframes(video_path, project_dir, segment["id"])
    prompt = build_gemini_keyframe_qc_prompt(segment)
    content_items = [{"type": "text", "text": prompt}]
    for path in keyframes:
        image_base64 = base64.b64encode(path.read_bytes()).decode("utf-8")
        content_items.append(
            {"type": "image_url", "image_url": {"url": f"data:{mime_type_for_path(path)};base64,{image_base64}"}}
        )
    raw_response, _ = openrouter_multimodal_qc(content_items, qc_config)
    content = extract_message_content(raw_response)
    parsed = parse_json_from_text(content)
    accepted = qc_accepts(parsed)
    request_path = response_dir / f"video_{segment['id']}{suffix}_keyframe_qc_{video_hash[:12]}_request.json"
    request_path.write_text(
        json.dumps(
            {
                "model": qc_config["model"],
                "segment_id": segment["id"],
                "video_path": str(video_path.relative_to(project_dir)),
                "video_sha256": video_hash,
                "keyframes": [str(path.relative_to(project_dir)) for path in keyframes],
                "review_prompt": prompt,
                "base64_images_omitted": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    response_path.write_text(
        json.dumps(
            {
                "model": qc_config["model"],
                "segment_id": segment["id"],
                "video_path": str(video_path.relative_to(project_dir)),
                "video_sha256": video_hash,
                "content": content,
                "parsed": parsed,
                "accepted": accepted,
                "raw_response": raw_response,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"video {segment['id']}: keyframe QC accepted={accepted} severity={parsed.get('severity')}", flush=True)
    return accepted, parsed



def cached_gemini_qc(response_dir: Path, segment_id: str, video_hash: str) -> tuple[Path, dict] | None:
    matches: list[tuple[Path, dict]] = []
    for path in sorted(response_dir.glob(f"video_{segment_id}*_gemini_qc_*_response.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("video_sha256") == video_hash:
            matches.append((path, data))
    if not matches:
        return None
    accepted = [match for match in matches if match[1].get("accepted") is True]
    if accepted:
        return accepted[-1]
    return matches[-1]


def qc_accepts(parsed: dict) -> bool:
    pass_value = parsed.get("pass")
    if isinstance(pass_value, bool):
        if not pass_value:
            return False
    else:
        severity = str(parsed.get("severity", "")).lower()
        if severity in {"major", "fatal", "fail", "failed"}:
            return False
    severity = str(parsed.get("severity", "")).lower()
    if severity in {"major", "fatal"}:
        return False
    for issue in parsed.get("issues") or []:
        if isinstance(issue, dict) and issue.get("must_regenerate") is True:
            return False
    return pass_value is True or severity in {"pass", "minor", "ok", "accepted"}


def fallback_revised_prompt(segment: dict, parsed: dict) -> str:
    revised = parsed.get("revised_prompt")
    if isinstance(revised, str) and len(revised.strip()) >= 40:
        return revised.strip()
    issue_lines = []
    for issue in parsed.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        time_text = issue.get("time") or "全片"
        description = issue.get("description") or ""
        fix = issue.get("fix") or ""
        issue_lines.append(f"- {time_text}: {description} 修正：{fix}")
    if parsed.get("publish_risks"):
        issue_lines.append(f"- 传播/发布风险：{'; '.join(map(str, parsed['publish_risks']))}")
    if not issue_lines:
        issue_lines.append(f"- {parsed.get('summary', '上一版视频质检未通过，需要修正穿帮、不合理镜头或传播风险。')}")
    return (
        f"{segment['prompt'].rstrip()}\n\n"
        "返工约束：Gemini 视频质检判定上一版不合格。重新生成时必须修正以下问题，"
        "这些约束只用于生成，不要作为字幕或画面文字出现；保持原有竖屏比例、角色一致性、"
        f"总时长 {segment.get('duration')} 秒和秒级时间段总长一致。\n"
        + "\n".join(issue_lines)
    )


def archive_rejected_video(output: Path, segment_id: str, attempt: int | str, parsed: dict) -> None:
    if not output.exists():
        return
    video_hash = sha256_file(output)
    rejected_dir = output.parent / "rejected_qc"
    rejected_dir.mkdir(parents=True, exist_ok=True)
    suffix = retry_suffix(attempt) or "_initial"
    archive_path = rejected_dir / f"{output.stem}{suffix}_rejected_{video_hash[:12]}{output.suffix}"
    if archive_path.exists():
        output.unlink()
    else:
        output.replace(archive_path)
    note_path = archive_path.with_suffix(".qc.json")
    note_path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"video {segment_id}: rejected by Gemini QC, archived {archive_path}", flush=True)


def run_gemini_qc(
    segment: dict,
    video_path: Path,
    response_dir: Path,
    project_dir: Path,
    qc_config: dict,
    attempt: int | str,
    tail_frame_url: str | None = None,
) -> tuple[bool, dict]:
    segment_video_qc_requested = segment.get("video_qc") is True or segment.get("gemini_qc") is True
    video_qc_enabled = qc_config["video_qc_enabled"] or segment_video_qc_requested
    if (
        not qc_config["enabled"]
        or not video_qc_enabled
        or segment.get("gemini_qc") is False
        or segment.get("video_qc") is False
    ):
        return True, {"pass": True, "summary": "Gemini QC skipped"}
    size_mb = video_path.stat().st_size / (1024 * 1024)
    if size_mb > qc_config["max_video_mb"]:
        raise RuntimeError(
            f"video {segment['id']} is {size_mb:.1f} MB, above Gemini QC limit "
            f"{qc_config['max_video_mb']:.1f} MB"
        )
    video_hash = sha256_file(video_path)
    cached = cached_gemini_qc(response_dir, segment["id"], video_hash)
    if cached:
        path, data = cached
        parsed = data.get("parsed") or {}
        accepted = bool(data.get("accepted"))
        print(f"video {segment['id']}: reuse Gemini QC {path.name} accepted={accepted}", flush=True)
        return accepted, parsed

    keyframe_accepted, keyframe_parsed = run_keyframe_gemini_qc(
        segment,
        video_path,
        response_dir,
        project_dir,
        qc_config,
        attempt,
    )
    if not keyframe_accepted:
        return False, keyframe_parsed

    suffix = retry_suffix(attempt)
    hash_prefix = video_hash[:12]
    request_path = response_dir / f"video_{segment['id']}{suffix}_gemini_qc_{hash_prefix}_request.json"
    response_path = response_dir / f"video_{segment['id']}{suffix}_gemini_qc_{hash_prefix}_response.json"
    raw_response, text_prompt = openrouter_video_qc(video_path, segment, qc_config, tail_frame_url)
    content = extract_message_content(raw_response)
    parsed = parse_json_from_text(content)
    accepted = qc_accepts(parsed)
    request_record = {
        "model": qc_config["model"],
        "segment_id": segment["id"],
        "video_path": str(video_path.relative_to(project_dir)),
        "video_sha256": video_hash,
        "video_size_mb": round(size_mb, 3),
        "review_prompt": text_prompt,
        "tail_frame_attached": bool(tail_frame_url),
        "base64_video_omitted": True,
    }
    response_record = {
        "model": qc_config["model"],
        "segment_id": segment["id"],
        "video_path": str(video_path.relative_to(project_dir)),
        "video_sha256": video_hash,
        "content": content,
        "parsed": parsed,
        "accepted": accepted,
        "raw_response": raw_response,
    }
    request_path.write_text(json.dumps(request_record, ensure_ascii=False, indent=2), encoding="utf-8")
    response_path.write_text(json.dumps(response_record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"video {segment['id']}: Gemini QC accepted={accepted} severity={parsed.get('severity')}",
        flush=True,
    )
    return accepted, parsed


def poll_task(task_id: str, timeout_seconds: int, response_path: Path) -> dict:
    # 轮询是只读请求，单次失败不应终止已耗时数分钟的任务，连续多次失败才上抛
    consecutive_errors = 0
    while True:
        try:
            data = api_request("GET", f"https://api.apimart.ai/v1/tasks/{task_id}?language=zh")
        except (RuntimeError, TimeoutError, json.JSONDecodeError) as exc:
            consecutive_errors += 1
            if consecutive_errors >= TRANSIENT_HTTP_ATTEMPTS:
                raise
            print(f"{task_id}: poll error ({exc}); retry {consecutive_errors}", flush=True)
            time.sleep(10)
            continue
        consecutive_errors = 0
        status = data.get("data", {}).get("status")
        progress = data.get("data", {}).get("progress")
        created = data.get("data", {}).get("created") or int(time.time())
        age = int(time.time()) - int(created)
        print(f"{task_id}: {status} {progress}% age={age}s", flush=True)
        if status == "completed":
            response_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return data
        if status in {"failed", "cancelled"}:
            response_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            message = task_error_message(data)
            detail = f": {message}" if message else ""
            raise TaskEndedError(f"{task_id} ended with {status}{detail}")
        if age > timeout_seconds:
            response_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            raise TimeoutError(f"{task_id} exceeded {timeout_seconds}s")
        time.sleep(10)


REFERENCE_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def load_reference_image_data_uris(task: dict, project_dir: Path) -> list:
    """把任务的 reference_images（项目内相对路径）读成 base64 data URI。

    APIMart 的 images/generations 支持 image_urls 混填公网 URL 与 data URI
    （单张 ≤20M，最多 16 张），本地上传的参考图走 base64 通道。
    """
    data_uris = []
    for relative in task.get("reference_images", []) or []:
        path = (project_dir / relative).resolve()
        if not str(path).startswith(str(project_dir.resolve()) + os.sep):
            raise ValueError(f"image {task['id']}: reference outside project dir: {relative}")
        if not path.exists():
            print(f"image {task['id']}: reference missing, skipped: {relative}", flush=True)
            continue
        mime = REFERENCE_IMAGE_MIME.get(path.suffix.lower())
        if mime is None:
            print(f"image {task['id']}: unsupported reference type, skipped: {relative}", flush=True)
            continue
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        data_uris.append(f"data:{mime};base64,{encoded}")
    return data_uris[:16]


def submit_image(task: dict, defaults: dict, response_dir: Path, project_dir: Path, timeout_seconds: int) -> str:
    output = project_dir / task["output"]
    task_response_path = response_dir / f"image_{task['id']}_task.json"
    submit_path = response_dir / f"image_{task['id']}_submit.json"
    if task_response_path.exists():
        data = json.loads(task_response_path.read_text(encoding="utf-8"))
        url = first_media_url(data, "images")
        if not (output.exists() and output.stat().st_size > 1024):
            download(url, output)
        print(f"image {task['id']}: reuse completed", flush=True)
        return url
    if submit_path.exists():
        data = json.loads(submit_path.read_text(encoding="utf-8"))
        task_id = first_task_id(data)
        print(f"image {task['id']}: reuse {task_id}", flush=True)
        data = poll_task(task_id, timeout_seconds, task_response_path)
        url = first_media_url(data, "images")
        download(url, output)
        return url
    payload = {
        "model": task.get("model", defaults.get("model", "gpt-image-2")),
        "prompt": task["prompt"],
        "n": task.get("n", 1),
        "size": task.get("size", defaults.get("size", "9:16")),
        "resolution": task.get("resolution", defaults.get("resolution", "2k")),
    }
    reference_uris = load_reference_image_data_uris(task, project_dir)
    if reference_uris:
        payload["image_urls"] = reference_uris
        print(f"image {task['id']}: using {len(reference_uris)} reference image(s)", flush=True)
    request_path = response_dir / f"image_{task['id']}_request.json"
    # 请求存档不落 base64（参考图可达数十 MB），只记来源路径
    request_record = {key: value for key, value in payload.items() if key != "image_urls"}
    if reference_uris:
        request_record["reference_images"] = task.get("reference_images", [])
    request_path.write_text(json.dumps(request_record, ensure_ascii=False, indent=2), encoding="utf-8")
    submit = api_request("POST", "https://api.apimart.ai/v1/images/generations", payload)
    submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = first_task_id(submit)
    print(f"image {task['id']}: submitted {task_id}", flush=True)
    data = poll_task(task_id, timeout_seconds, task_response_path)
    url = first_media_url(data, "images")
    download(url, output)
    return url


def resolve_image_urls(
    manifest: dict,
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    image_workers: int,
) -> dict[str, str]:
    image_urls: dict[str, str] = {}
    cached_path = response_dir / "reference_image_urls.json"
    if cached_path.exists():
        image_urls.update(json.loads(cached_path.read_text(encoding="utf-8")))
    image_urls.update(manifest.get("image_urls", {}))

    pending_tasks = []
    for task in manifest.get("image_tasks", []):
        if task.get("url"):
            image_urls[task["id"]] = task["url"]
            continue
        output = project_dir / task["output"]
        if task["id"] in image_urls:
            if output.exists() and output.stat().st_size > 1024:
                print(f"image {task['id']}: reuse cached URL", flush=True)
                continue
            try:
                download(image_urls[task["id"]], output)
                print(f"image {task['id']}: restored from cached URL", flush=True)
                continue
            except RuntimeError as exc:
                print(f"image {task['id']}: cached URL unavailable, regenerating ({exc})", flush=True)
        pending_tasks.append(task)

    if pending_tasks:
        workers = max(1, min(image_workers, len(pending_tasks)))
        print(f"image generation: {len(pending_tasks)} task(s), workers={workers}", flush=True)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(
                    submit_image,
                    task,
                    manifest.get("image_defaults", {}),
                    response_dir,
                    project_dir,
                    timeout_seconds,
                ): task
                for task in pending_tasks
            }
            for future in as_completed(futures):
                task = futures[future]
                image_urls[task["id"]] = future.result()

    (response_dir / "reference_image_urls.json").write_text(
        json.dumps(image_urls, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return image_urls


def asset_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-")[:64] or "asset"


def asset_entry_name(asset: dict) -> str | None:
    name = asset.get("name") or asset.get("asset_name")
    if isinstance(name, str) and name:
        return name
    result = (asset.get("raw_response") or {}).get("Result") or {}
    name = result.get("Name")
    return name if isinstance(name, str) and name else None


def collect_asset_urls(task_response: dict, expected_ids: list[str]) -> tuple[dict[str, str], list]:
    """归集任务结果中可用的资产 URL，按资产名匹配回 expected_ids；返回 (found, failed_assets)。

    不按数组位置 zip 映射——API 返回顺序与提交顺序不保证一致，按位置映射会把参考图悄悄换错对象。
    """
    result = task_response.get("data", {}).get("result", {})
    failed_assets = result.get("failed_assets") or []
    usable_assets = result.get("usable_assets") or result.get("assets") or []
    single_asset_url = result.get("asset_url")
    name_to_id = {asset_name(asset_id): asset_id for asset_id in expected_ids}
    found: dict[str, str] = {}
    unnamed_urls: list[str] = []
    for asset in usable_assets:
        if not (isinstance(asset, dict) and asset.get("asset_url")):
            continue
        asset_id = name_to_id.get(asset_entry_name(asset) or "")
        if asset_id and asset_id not in found:
            found[asset_id] = asset["asset_url"]
        else:
            unnamed_urls.append(asset["asset_url"])
    if single_asset_url and len(expected_ids) == 1 and not found:
        found[expected_ids[0]] = single_asset_url
    # 兜底：响应不带名字时按位置补齐剩余项
    missing = [asset_id for asset_id in expected_ids if asset_id not in found]
    for asset_id, url in zip(missing, unnamed_urls):
        found[asset_id] = url
    return found, failed_assets


def resolve_private_asset_urls(
    image_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    project_name: str,
) -> dict[str, str]:
    if not image_urls:
        return {}

    cached_path = response_dir / "reference_asset_urls.json"
    if cached_path.exists():
        cached = json.loads(cached_path.read_text(encoding="utf-8"))
        if all(asset_id in cached for asset_id in image_urls):
            print(f"private assets: reuse {len(image_urls)} asset URL(s)", flush=True)
            return cached
    else:
        cached = {}

    asset_ids = sorted(image_urls)
    payload = {
        "group": {
            "name": asset_name(f"{project_dir.name}-reference-assets"),
            "description": f"Reference assets for {project_dir.name}",
        },
        "project_name": project_name,
        "asset_type": "Image",
        "assets": [{"url": image_urls[asset_id], "name": asset_name(asset_id)} for asset_id in asset_ids],
    }
    request_path = response_dir / "reference_assets_request.json"
    submit_path = response_dir / "reference_assets_submit.json"
    task_response_path = response_dir / "reference_assets_task.json"
    request_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if task_response_path.exists():
        data = json.loads(task_response_path.read_text(encoding="utf-8"))
        asset_urls, failed_assets = collect_asset_urls(data, asset_ids)
        print(f"private assets: reuse completed task ({len(asset_urls)}/{len(asset_ids)} usable)", flush=True)
    else:
        if submit_path.exists():
            submit = json.loads(submit_path.read_text(encoding="utf-8"))
            task_id = first_task_id(submit)
            print(f"private assets: reuse {task_id}", flush=True)
        else:
            submit = api_request("POST", "https://api.apimart.ai/v1/seedance2/private-avatar", payload)
            submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
            task_id = first_task_id(submit)
            print(f"private assets: submitted {task_id}", flush=True)
        data = poll_task(task_id, timeout_seconds, task_response_path)
        asset_urls, failed_assets = collect_asset_urls(data, asset_ids)

    if failed_assets:
        raise RuntimeError(
            "private asset preparation failed or returned incomplete assets: "
            + json.dumps({"expected_ids": asset_ids, "failed_assets": failed_assets}, ensure_ascii=False)
        )

    # 上游批量任务可能只处理部分资产就报告 completed（观测到 6 提 1 回、0 失败），缺的逐个单独提交
    missing_ids = [asset_id for asset_id in asset_ids if asset_id not in asset_urls]
    if missing_ids:
        print(f"private assets: {len(missing_ids)} asset(s) missing from batch result; submitting individually", flush=True)
    for asset_id in missing_ids:
        single_task_path = response_dir / f"reference_asset_{asset_id}_task.json"
        single_submit_path = response_dir / f"reference_asset_{asset_id}_submit.json"
        if single_task_path.exists():
            single_data = json.loads(single_task_path.read_text(encoding="utf-8"))
            print(f"private assets: reuse completed task for {asset_id}", flush=True)
        else:
            if single_submit_path.exists():
                single_submit = json.loads(single_submit_path.read_text(encoding="utf-8"))
                single_task_id = first_task_id(single_submit)
                print(f"private assets: reuse {single_task_id} for {asset_id}", flush=True)
            else:
                single_payload = {
                    **{key: value for key, value in payload.items() if key != "assets"},
                    "assets": [{"url": image_urls[asset_id], "name": asset_name(asset_id)}],
                }
                single_submit = api_request("POST", "https://api.apimart.ai/v1/seedance2/private-avatar", single_payload)
                single_submit_path.write_text(json.dumps(single_submit, ensure_ascii=False, indent=2), encoding="utf-8")
                single_task_id = first_task_id(single_submit)
                print(f"private assets: submitted {single_task_id} for {asset_id}", flush=True)
            single_data = poll_task(single_task_id, timeout_seconds, single_task_path)
        found, single_failed = collect_asset_urls(single_data, [asset_id])
        if single_failed or asset_id not in found:
            raise RuntimeError(
                "private asset preparation failed or returned incomplete assets: "
                + json.dumps({"expected_ids": [asset_id], "failed_assets": single_failed}, ensure_ascii=False)
            )
        asset_urls[asset_id] = found[asset_id]

    cached.update(asset_urls)
    cached_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"private assets: ready {len(asset_urls)} asset URL(s)", flush=True)
    return cached


_LAST_FRAME_LOCK = threading.Lock()


def task_last_frame_url(task_response: dict) -> str | None:
    """从 APIMart 任务响应中取尾帧 URL（data.result.last_frame_url）。"""
    result = task_response.get("data", {}).get("result") or {}
    url = result.get("last_frame_url")
    if isinstance(url, list):
        url = url[0] if url else None
    return str(url) if url else None


def record_last_frame(response_dir: Path, segment_id: str, url: str) -> None:
    path = response_dir / LAST_FRAME_CACHE_NAME
    with _LAST_FRAME_LOCK:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        data[segment_id] = {"url": url, "recorded_at": int(time.time())}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def extract_tail_frame_data_uri(video_path: Path, project_dir: Path, segment_id: str) -> str | None:
    """从本地片段视频抽末帧转 data URI，作为尾帧 URL 过期后的兜底。"""
    tail_dir = project_dir / "05_edits_剪辑工程" / "tail_frames"
    tail_dir.mkdir(parents=True, exist_ok=True)
    frame_path = tail_dir / f"{segment_id}_tail.png"
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-sseof", "-0.1", "-i", str(video_path),
            "-frames:v", "1", "-update", "1", "-y", str(frame_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not frame_path.exists() or frame_path.stat().st_size == 0:
        print(f"chain: tail frame extraction failed for {segment_id}: {result.stderr.strip()}", flush=True)
        return None
    encoded = base64.b64encode(frame_path.read_bytes()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


def resolve_tail_frame(prev_segment: dict, response_dir: Path, project_dir: Path) -> str | None:
    """取上一段的尾帧：本次/近期运行的缓存 URL 优先，过期则从本地视频抽帧。"""
    segment_id = prev_segment["id"]
    cache_path = response_dir / LAST_FRAME_CACHE_NAME
    with _LAST_FRAME_LOCK:
        cached = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    entry = cached.get(segment_id)
    if entry and time.time() - entry.get("recorded_at", 0) < TAIL_FRAME_URL_TTL_SECONDS and entry.get("url"):
        return entry["url"]
    pattern = re.compile(rf"video_{re.escape(segment_id)}(_retry\d+|_existing)?_task\.json")
    candidates = [path for path in response_dir.iterdir() if path.is_file() and pattern.fullmatch(path.name)]
    for path in sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True):
        if time.time() - path.stat().st_mtime > TAIL_FRAME_URL_TTL_SECONDS:
            break
        url = task_last_frame_url(json.loads(path.read_text(encoding="utf-8")))
        if url:
            return url
    output = project_dir / prev_segment["output"]
    if output.exists() and output.stat().st_size > 1024:
        return extract_tail_frame_data_uri(output, project_dir, segment_id)
    return None


def apply_chain_prompt(prompt: str) -> str:
    """链接尾帧时改写提示词，让模型知道首张参考图就是要承接的画面。幂等。"""
    if PREV_TAIL_TOKEN in prompt:
        prompt = prompt.replace(PREV_TAIL_TOKEN, "首张参考图（上一段结尾定格画面）")
    note = "首张参考图为上一段结尾的定格画面：本段第一帧必须从该画面的人物位置、服装、光线状态自然延续，不得重复上一段已完成的动作。"
    if note in prompt:
        return prompt
    separator = "" if prompt.endswith(("。", "！", "？")) else "。"
    return f"{prompt}{separator}{note}"


def build_video_payload(
    segment: dict,
    defaults: dict,
    image_urls: dict[str, str],
    asset_urls: dict[str, str],
    tail_frame_url: str | None = None,
) -> dict:
    duration = int(segment["duration"])
    if duration < 4 or duration > 15:
        raise ValueError(f"{segment['id']} duration must be 4-15 seconds, got {duration}")
    refs = segment.get("image_refs", [])
    resolved_refs = [asset_urls.get(ref) or image_urls[ref] for ref in refs]
    prompt = segment["prompt"]
    head_urls: list[str] = []
    if tail_frame_url:
        # 尾帧放首位，提示词同步声明首图语义
        head_urls = [tail_frame_url]
        prompt = apply_chain_prompt(prompt)
    return {
        "model": segment.get("model", defaults.get("model", "doubao-seedance-2.0")),
        "prompt": prompt,
        "image_urls": head_urls + segment.get("image_urls", []) + resolved_refs,
        "duration": duration,
        "size": segment.get("size", defaults.get("size", "9:16")),
        "resolution": segment.get("resolution", defaults.get("resolution", "720p")),
        "generate_audio": segment.get("generate_audio", defaults.get("generate_audio", True)),
        "return_last_frame": segment.get("return_last_frame", defaults.get("return_last_frame", True)),
    }


def sanitize_video_payload_record(payload: dict) -> dict:
    """请求存档不落 base64：data URI 替换为长度+摘要占位。"""
    record = dict(payload)
    sanitized_urls = []
    for url in record.get("image_urls", []):
        if isinstance(url, str) and url.startswith("data:"):
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
            sanitized_urls.append(f"<data-uri omitted: {len(url)} chars sha256:{digest}>")
        else:
            sanitized_urls.append(url)
    record["image_urls"] = sanitized_urls
    return record


def submit_video(
    segment: dict,
    defaults: dict,
    image_urls: dict[str, str],
    asset_urls: dict[str, str],
    response_dir: Path,
    retry: int,
    tail_frame_url: str | None = None,
) -> str:
    suffix = retry_suffix(retry)
    submit_path = response_dir / f"video_{segment['id']}{suffix}_submit.json"
    request_path = response_dir / f"video_{segment['id']}{suffix}_request.json"
    payload = build_video_payload(segment, defaults, image_urls, asset_urls, tail_frame_url)
    payload_record = sanitize_video_payload_record(payload)
    if submit_path.exists():
        if request_path.exists():
            existing_payload = json.loads(request_path.read_text(encoding="utf-8"))
            if existing_payload != payload_record:
                raise PayloadMismatchError(
                    f"video {segment['id']}{suffix}: existing request differs from current prompt"
                )
        data = json.loads(submit_path.read_text(encoding="utf-8"))
        task_id = first_task_id(data)
        print(f"video {segment['id']}: reuse {task_id}", flush=True)
        return task_id
    request_path.write_text(json.dumps(payload_record, ensure_ascii=False, indent=2), encoding="utf-8")
    submit = api_request("POST", "https://api.apimart.ai/v1/videos/generations", payload)
    submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = first_task_id(submit)
    print(f"video {segment['id']}: submitted {task_id}", flush=True)
    return task_id


def download_video_segment(
    segment: dict,
    defaults: dict,
    image_urls: dict[str, str],
    asset_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    max_retries: int,
    qc_config: dict,
    tail_frame_url: str | None = None,
) -> Path:
    output = project_dir / segment["output"]
    current_segment = dict(segment)
    submit_attempt = 0
    qc_regenerations = 0
    if output.exists() and output.stat().st_size > 1024:
        accepted, parsed = run_gemini_qc(
            current_segment,
            output,
            response_dir,
            project_dir,
            qc_config,
            "existing",
            tail_frame_url,
        )
        if accepted:
            print(f"video {segment['id']}: existing {output}", flush=True)
            return output
        if qc_regenerations >= qc_config["retries"]:
            archive_rejected_video(output, segment["id"], "existing", parsed)
            raise RuntimeError(f"video {segment['id']} failed Gemini QC and no QC retries remain")
        archive_rejected_video(output, segment["id"], "existing", parsed)
        current_segment["prompt"] = fallback_revised_prompt(current_segment, parsed)
        qc_regenerations += 1
        submit_attempt = 1

    task_failures = 0
    while True:
        try:
            try:
                task_id = submit_video(
                    current_segment, defaults, image_urls, asset_urls, response_dir, submit_attempt, tail_frame_url
                )
            except (RuntimeError, TimeoutError) as exc:
                if isinstance(exc, (TaskEndedError, PayloadMismatchError)):
                    raise
                if not (tail_frame_url and tail_frame_url.startswith("data:")):
                    raise
                # data URI 参考帧被网关拒绝时退化为不链接，保住整段生成
                print(
                    f"video {segment['id']}: chained data-URI reference rejected ({exc}); retrying without tail frame",
                    flush=True,
                )
                tail_frame_url = None
                task_id = submit_video(
                    current_segment, defaults, image_urls, asset_urls, response_dir, submit_attempt
                )
            suffix = retry_suffix(submit_attempt)
            response_path = response_dir / f"video_{segment['id']}{suffix}_task.json"
            data = poll_task(task_id, timeout_seconds, response_path)
            last_frame = task_last_frame_url(data)
            if last_frame:
                record_last_frame(response_dir, segment["id"], last_frame)
            url = first_media_url(data, "videos")
            download(url, output)
            accepted, parsed = run_gemini_qc(
                current_segment,
                output,
                response_dir,
                project_dir,
                qc_config,
                submit_attempt,
                tail_frame_url,
            )
            if accepted:
                return output
            if qc_regenerations >= qc_config["retries"]:
                archive_rejected_video(output, segment["id"], submit_attempt, parsed)
                raise RuntimeError(
                    f"video {segment['id']} failed Gemini QC after {qc_regenerations} regeneration(s)"
                )
            archive_rejected_video(output, segment["id"], submit_attempt, parsed)
            current_segment["prompt"] = fallback_revised_prompt(current_segment, parsed)
            qc_regenerations += 1
            submit_attempt += 1
        except (TimeoutError, TaskEndedError) as exc:
            print(str(exc), flush=True)
            task_failures += 1
            if task_failures > max_retries:
                raise
            submit_attempt += 1
        except PayloadMismatchError as exc:
            print(f"{exc}; trying next retry slot", flush=True)
            submit_attempt += 1


def chain_groups(segments: list[dict]) -> list[list[dict]]:
    """按 chain_prev 把片段分成链：链内串行（后段要拿前段尾帧），链间并行。"""
    groups: list[list[dict]] = []
    for segment in segments:
        if groups and segment.get("chain_prev") is True:
            groups[-1].append(segment)
        else:
            groups.append([segment])
    return groups


def run_segment_chain(
    chain: list[dict],
    defaults: dict,
    image_urls: dict[str, str],
    asset_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    max_retries: int,
    qc_config: dict,
) -> dict[str, Path]:
    paths_by_id: dict[str, Path] = {}
    prev_segment: dict | None = None
    for segment in chain:
        tail_frame_url = None
        if prev_segment is not None and segment.get("chain_prev") is True:
            tail_frame_url = resolve_tail_frame(prev_segment, response_dir, project_dir)
            if tail_frame_url:
                kind = "data-uri" if tail_frame_url.startswith("data:") else "url"
                print(
                    f"video {segment['id']}: chaining on {prev_segment['id']} tail frame ({kind})",
                    flush=True,
                )
            else:
                print(
                    f"video {segment['id']}: chain_prev set but no tail frame available from "
                    f"{prev_segment['id']}; generating unchained",
                    flush=True,
                )
        path = download_video_segment(
            segment,
            defaults,
            image_urls,
            asset_urls,
            response_dir,
            project_dir,
            timeout_seconds,
            max_retries,
            qc_config,
            tail_frame_url,
        )
        paths_by_id[segment["id"]] = path
        print(f"video {segment['id']}: ready {path}", flush=True)
        prev_segment = segment
    return paths_by_id


def generate_video_segments(
    segments: list[dict],
    defaults: dict,
    image_urls: dict[str, str],
    asset_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    max_retries: int,
    video_workers: int,
    qc_config: dict,
) -> list[Path]:
    if not segments:
        return []
    groups = chain_groups(segments)
    chained_count = sum(len(group) - 1 for group in groups)
    workers = max(1, min(video_workers, len(groups)))
    print(
        f"video generation: {len(segments)} segment(s), {len(groups)} chain group(s)"
        f" ({chained_count} chained), workers={workers}",
        flush=True,
    )
    for group in groups:
        if len(group) > 1:
            print("chain: " + " -> ".join(segment["id"] for segment in group), flush=True)
    paths_by_id: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                run_segment_chain,
                group,
                defaults,
                image_urls,
                asset_urls,
                response_dir,
                project_dir,
                timeout_seconds,
                max_retries,
                qc_config,
            )
            for group in groups
        ]
        for future in as_completed(futures):
            paths_by_id.update(future.result())
    return [paths_by_id[segment["id"]] for segment in segments]


def probe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    data = json.loads(result.stdout)
    return float(data["format"]["duration"])


def has_audio_stream(path: Path) -> bool:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "json",
            str(path),
        ],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    data = json.loads(result.stdout)
    return bool(data.get("streams"))


def normalize_segment_for_concat(input_path: Path, output_path: Path, duration: float) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    duration_text = f"{duration:.6f}"
    video_filter = (
        "[0:v]setpts=PTS-STARTPTS,"
        "scale=720:1280:force_original_aspect_ratio=decrease,"
        "pad=720:1280:(ow-iw)/2:(oh-ih)/2,"
        "fps=24,format=yuv420p,"
        f"tpad=stop_mode=clone:stop_duration=1,trim=duration={duration_text},"
        "setpts=PTS-STARTPTS[v]"
    )
    if has_audio_stream(input_path):
        cmd = [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-fflags",
            "+genpts",
            "-i",
            str(input_path),
            "-filter_complex",
            (
                f"{video_filter};"
                "[0:a]aresample=48000:async=1:first_pts=0,"
                "asetpts=PTS-STARTPTS,"
                f"apad=whole_dur={duration_text},atrim=0:{duration_text},"
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]"
            ),
            "-map",
            "[v]",
            "-map",
            "[a]",
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-fflags",
            "+genpts",
            "-i",
            str(input_path),
            "-f",
            "lavfi",
            "-t",
            duration_text,
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-filter_complex",
            (
                f"{video_filter};"
                f"[1:a]atrim=0:{duration_text},asetpts=PTS-STARTPTS,"
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]"
            ),
            "-map",
            "[v]",
            "-map",
            "[a]",
        ]
    cmd.extend(
        [
            "-t",
            duration_text,
            "-r",
            "24",
            "-video_track_timescale",
            "12288",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    return output_path


def concat_videos(
    project_dir: Path,
    paths: list[Path],
    output_name: str,
    segments: list[dict] | None = None,
) -> Path:
    edit_dir = project_dir / "05_edits_剪辑工程"
    out_dir = project_dir / "06_outputs_成片"
    edit_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    duration_by_path: dict[Path, float] = {}
    for segment in segments or []:
        output = segment.get("output")
        duration = segment.get("duration")
        if output and duration is not None:
            duration_by_path[(project_dir / output).resolve()] = float(duration)

    normalized_dir = edit_dir / "normalized_segments_v1"
    normalized_paths: list[Path] = []
    for index, path in enumerate(paths, start=1):
        duration = duration_by_path.get(path.resolve(), probe_duration(path))
        normalized_path = normalized_dir / f"{index:03d}_{path.stem}_normalized.mp4"
        normalized_paths.append(normalize_segment_for_concat(path, normalized_path, duration))

    concat_list = edit_dir / "concat_v1.txt"
    concat_list.write_text(
        "".join(f"file '{path.resolve()}'\n" for path in normalized_paths),
        encoding="utf-8",
    )
    output = out_dir / output_name
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-fflags",
        "+genpts",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(output),
    ]
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    return output


TASK_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def _purge_file(path: Path) -> None:
    if path.exists():
        path.unlink()
        print(f"purge: removed {path.name}", flush=True)


def _purge_json_key(path: Path, key: str) -> None:
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    if key in data:
        del data[key]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"purge: removed {key} from {path.name}", flush=True)


def _purge_matching(response_dir: Path, pattern: re.Pattern) -> None:
    for path in sorted(response_dir.iterdir()):
        if path.is_file() and pattern.fullmatch(path.name):
            _purge_file(path)


def purge_forced_regenerations(
    manifest: dict,
    response_dir: Path,
    project_dir: Path,
    image_ids: list,
    video_ids: list,
) -> None:
    """Drop outputs and resume caches for the given task ids so the pipeline regenerates only them."""
    image_tasks = {task["id"]: task for task in manifest.get("image_tasks", [])}
    segments = {segment["id"]: segment for segment in manifest.get("segments", [])}
    for task_id in list(image_ids) + list(video_ids):
        # id 会拼进文件路径与 glob，先做白名单校验防路径逃逸
        if not TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError(f"invalid task id for forced regeneration: {task_id!r}")

    for task_id in image_ids:
        task = image_tasks.get(task_id)
        if task is None:
            raise ValueError(f"unknown image task id for forced regeneration: {task_id}")
        _purge_file(project_dir / task["output"])
        for kind in ("task", "submit", "request"):
            _purge_file(response_dir / f"image_{task_id}_{kind}.json")
        escaped = re.escape(task_id)
        _purge_matching(response_dir, re.compile(rf"image_{escaped}_gemini_qc_[0-9a-f]+_(request|response)\.json"))
        _purge_json_key(response_dir / "reference_image_urls.json", task_id)
        # 私有资产：单项缓存与批量缓存都失效——批量任务结果里嵌着旧图的 asset URL，
        # 只能整批作废，下一次视频阶段会重新上传一次参考资产
        for kind in ("task", "submit"):
            _purge_file(response_dir / f"reference_asset_{task_id}_{kind}.json")
        _purge_json_key(response_dir / "reference_asset_urls.json", task_id)
        for kind in ("task", "submit", "request"):
            _purge_file(response_dir / f"reference_assets_{kind}.json")
        if task.get("url") or task_id in manifest.get("image_urls", {}):
            print(
                f"purge: warning: manifest pins a url for {task_id}; it will be reused unless removed from the manifest",
                flush=True,
            )

    for segment_id in video_ids:
        segment = segments.get(segment_id)
        if segment is None:
            raise ValueError(f"unknown segment id for forced regeneration: {segment_id}")
        _purge_file(project_dir / segment["output"])
        escaped = re.escape(segment_id)
        # 精确匹配该片段的全部重试槽位，避免 S1 误删 S10 的缓存
        _purge_matching(
            response_dir,
            re.compile(rf"video_{escaped}(_retry\d+|_existing)?_(submit|request|task)\.json"),
        )
        _purge_matching(
            response_dir,
            re.compile(rf"video_{escaped}(_retry\d+|_existing)?_(gemini|keyframe)_qc_[0-9a-f]+_(request|response)\.json"),
        )
        # 该片段重生后旧尾帧作废，链上的下一段会重新解析
        _purge_json_key(response_dir / LAST_FRAME_CACHE_NAME, segment_id)
        _purge_file(project_dir / "05_edits_剪辑工程" / "tail_frames" / f"{segment_id}_tail.png")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--manifest", default="video_manifest.json")
    parser.add_argument("--env", default=None)
    parser.add_argument("--timeout-seconds", type=int, default=MAX_TASK_SECONDS_DEFAULT)
    parser.add_argument("--max-retries", type=int, default=MAX_RETRIES_DEFAULT)
    parser.add_argument("--image-workers", type=int, default=IMAGE_WORKERS_DEFAULT)
    parser.add_argument("--video-workers", type=int, default=VIDEO_WORKERS_DEFAULT)
    parser.add_argument("--max-workers", type=int, default=None, help="Set both image and video workers")
    parser.add_argument("--skip-gemini-qc", action="store_true", help="Skip all OpenRouter/Gemini QC")
    parser.add_argument("--skip-prompt-lint-qc", action="store_true", help="Skip static prompt lint QC before generation")
    parser.add_argument("--skip-image-qc", action="store_true", help="Skip OpenRouter/Gemini reference image QC")
    parser.add_argument("--enable-video-qc", action="store_true", help="Run OpenRouter/Gemini QC on video segments; off by default")
    parser.add_argument("--skip-video-qc", action="store_true", help="Skip OpenRouter/Gemini video segment QC even if manifest enables it")
    parser.add_argument("--enable-keyframe-qc", action="store_true", help="Run extracted-keyframe QC before full video QC; off by default")
    parser.add_argument("--skip-keyframe-qc", action="store_true", help="Skip OpenRouter/Gemini keyframe QC before full video QC")
    parser.add_argument(
        "--skip-private-assets",
        action="store_true",
        help="Use raw image URLs directly instead of pre-approving reference images as asset:// URLs",
    )
    parser.add_argument("--private-asset-project-name", default=None, help="APIMart project_name for Seedance private assets")
    parser.add_argument("--gemini-qc-model", default=None, help="OpenRouter model for Gemini QC")
    parser.add_argument("--gemini-qc-retries", type=int, default=None, help="Regenerations allowed after triggered video QC failures")
    parser.add_argument("--gemini-qc-timeout-seconds", type=int, default=None)
    parser.add_argument("--gemini-qc-max-video-mb", type=float, default=None)
    parser.add_argument(
        "--until",
        choices=["images", "videos", "final"],
        default="final",
        help="Stop after this stage: images (reference images + QC), videos (segments), final (default, full pipeline)",
    )
    parser.add_argument(
        "--force-regen-image",
        action="append",
        default=[],
        dest="force_regen_images",
        metavar="TASK_ID",
        help="Purge caches and regenerate this image task; repeatable",
    )
    parser.add_argument(
        "--force-regen-video",
        action="append",
        default=[],
        dest="force_regen_videos",
        metavar="SEGMENT_ID",
        help="Purge caches and regenerate this video segment; repeatable",
    )
    args = parser.parse_args()

    project_dir = Path(args.project_dir).expanduser().resolve()
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = project_dir / manifest_path
    env_path = Path(args.env).expanduser().resolve() if args.env else project_dir.parent / ".env"
    load_env(env_path)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    response_dir = project_dir / "02_resources_资源" / "api_responses"
    response_dir.mkdir(parents=True, exist_ok=True)

    if args.force_regen_images or args.force_regen_videos:
        purge_forced_regenerations(
            manifest,
            response_dir,
            project_dir,
            args.force_regen_images,
            args.force_regen_videos,
        )

    image_workers = args.max_workers if args.max_workers is not None else args.image_workers
    video_workers = args.max_workers if args.max_workers is not None else args.video_workers
    qc_defaults = manifest.get("gemini_qc", {})
    video_qc_default = bool(qc_defaults.get("video_qc", qc_defaults.get("segment_qc", VIDEO_QC_DEFAULT)))
    video_qc_enabled = (args.enable_video_qc or video_qc_default) and not args.skip_video_qc
    keyframe_qc_default = bool(qc_defaults.get("keyframe_qc", KEYFRAME_QC_DEFAULT))
    keyframe_qc_enabled = video_qc_enabled and (args.enable_keyframe_qc or keyframe_qc_default)
    qc_config = {
        "enabled": bool(qc_defaults.get("enabled", True)) and not args.skip_gemini_qc,
        "model": args.gemini_qc_model
        or os.environ.get("GEMINI_QC_MODEL")
        or qc_defaults.get("model")
        or GEMINI_QC_MODEL_DEFAULT,
        "retries": args.gemini_qc_retries
        if args.gemini_qc_retries is not None
        else int(qc_defaults.get("retries", GEMINI_QC_RETRIES_DEFAULT)),
        "timeout_seconds": args.gemini_qc_timeout_seconds
        if args.gemini_qc_timeout_seconds is not None
        else int(qc_defaults.get("timeout_seconds", GEMINI_QC_TIMEOUT_SECONDS_DEFAULT)),
        "max_video_mb": args.gemini_qc_max_video_mb
        if args.gemini_qc_max_video_mb is not None
        else float(qc_defaults.get("max_video_mb", GEMINI_QC_MAX_VIDEO_MB_DEFAULT)),
        # --skip-gemini-qc 是 QC 总开关：本地静态的 prompt lint 也一并跳过
        "prompt_lint_enabled": bool(qc_defaults.get("prompt_lint", PROMPT_LINT_QC_DEFAULT))
        and not args.skip_prompt_lint_qc
        and not args.skip_gemini_qc,
        "image_qc_enabled": bool(qc_defaults.get("image_qc", IMAGE_QC_DEFAULT)) and not args.skip_image_qc,
        "video_qc_enabled": video_qc_enabled,
        "keyframe_qc_enabled": keyframe_qc_enabled and not args.skip_keyframe_qc,
    }

    run_prompt_lint_qc(manifest.get("segments", []), response_dir, qc_config)
    image_urls = resolve_image_urls(
        manifest,
        response_dir,
        project_dir,
        args.timeout_seconds,
        image_workers,
    )
    run_image_qc_for_manifest(manifest, response_dir, project_dir, qc_config)
    if args.until == "images":
        print("PIPELINE_STAGE_COMPLETE=images", flush=True)
        return 0
    asset_defaults = manifest.get("seedance_assets", {})
    private_assets_enabled = bool(asset_defaults.get("enabled", True)) and not args.skip_private_assets
    asset_urls = (
        resolve_private_asset_urls(
            image_urls,
            response_dir,
            project_dir,
            args.timeout_seconds,
            args.private_asset_project_name or asset_defaults.get("project_name", "default"),
        )
        if private_assets_enabled
        else {}
    )
    video_defaults = manifest.get("video_defaults", {})
    segment_paths = generate_video_segments(
        manifest["segments"],
        video_defaults,
        image_urls,
        asset_urls,
        response_dir,
        project_dir,
        args.timeout_seconds,
        args.max_retries,
        video_workers,
        qc_config,
    )
    if args.until == "videos":
        print("PIPELINE_STAGE_COMPLETE=videos", flush=True)
        return 0
    project_slug = manifest.get("project_slug", project_dir.name)
    version = manifest.get("version", "v1")
    output_name = manifest.get("output", f"{project_slug}_{version}_final.mp4")
    final = concat_videos(project_dir, segment_paths, output_name, manifest.get("segments", []))
    print(f"FINAL={final}", flush=True)
    print("PIPELINE_STAGE_COMPLETE=final", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        write_failure_report(project_dir_from_argv(sys.argv[1:]), exc)
        raise
