#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


MAX_TASK_SECONDS_DEFAULT = 20 * 60
MAX_RETRIES_DEFAULT = 3
IMAGE_WORKERS_DEFAULT = 6
VIDEO_WORKERS_DEFAULT = 8


class TaskEndedError(RuntimeError):
    pass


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
    result = subprocess.run(cmd, text=True, input=input_data, capture_output=True)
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


def download(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["curl", "-sSL", url, "-o", str(path)], text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"download failed for {url}: {result.stderr}")


def poll_task(task_id: str, timeout_seconds: int, response_path: Path) -> dict:
    while True:
        data = api_request("GET", f"https://api.apimart.ai/v1/tasks/{task_id}?language=zh")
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
            raise TaskEndedError(f"{task_id} ended with {status}")
        if age > timeout_seconds:
            response_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            raise TimeoutError(f"{task_id} exceeded {timeout_seconds}s")
        time.sleep(10)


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
        task_id = data["data"][0]["task_id"]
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
    request_path = response_dir / f"image_{task['id']}_request.json"
    request_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    submit = api_request("POST", "https://api.apimart.ai/v1/images/generations", payload)
    submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = submit["data"][0]["task_id"]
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


def submit_video(segment: dict, defaults: dict, image_urls: dict[str, str], response_dir: Path, retry: int) -> str:
    suffix = "" if retry == 0 else f"_retry{retry}"
    submit_path = response_dir / f"video_{segment['id']}{suffix}_submit.json"
    if submit_path.exists():
        data = json.loads(submit_path.read_text(encoding="utf-8"))
        task_id = data["data"][0]["task_id"]
        print(f"video {segment['id']}: reuse {task_id}", flush=True)
        return task_id
    duration = int(segment["duration"])
    if duration < 4 or duration > 15:
        raise ValueError(f"{segment['id']} duration must be 4-15 seconds, got {duration}")
    refs = segment.get("image_refs", [])
    payload = {
        "model": segment.get("model", defaults.get("model", "doubao-seedance-2.0")),
        "prompt": segment["prompt"],
        "image_urls": segment.get("image_urls", []) + [image_urls[ref] for ref in refs],
        "duration": duration,
        "size": segment.get("size", defaults.get("size", "9:16")),
        "resolution": segment.get("resolution", defaults.get("resolution", "720p")),
        "generate_audio": segment.get("generate_audio", defaults.get("generate_audio", True)),
        "return_last_frame": segment.get("return_last_frame", defaults.get("return_last_frame", True)),
    }
    request_path = response_dir / f"video_{segment['id']}{suffix}_request.json"
    request_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    submit = api_request("POST", "https://api.apimart.ai/v1/videos/generations", payload)
    submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = submit["data"][0]["task_id"]
    print(f"video {segment['id']}: submitted {task_id}", flush=True)
    return task_id


def download_video_segment(
    segment: dict,
    defaults: dict,
    image_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    max_retries: int,
) -> Path:
    output = project_dir / segment["output"]
    if output.exists() and output.stat().st_size > 1024:
        print(f"video {segment['id']}: existing {output}", flush=True)
        return output
    retry = 0
    while True:
        task_id = submit_video(segment, defaults, image_urls, response_dir, retry)
        suffix = "" if retry == 0 else f"_retry{retry}"
        response_path = response_dir / f"video_{segment['id']}{suffix}_task.json"
        try:
            data = poll_task(task_id, timeout_seconds, response_path)
            url = first_media_url(data, "videos")
            download(url, output)
            return output
        except (TimeoutError, TaskEndedError) as exc:
            print(str(exc), flush=True)
            retry += 1
            if retry > max_retries:
                raise


def generate_video_segments(
    segments: list[dict],
    defaults: dict,
    image_urls: dict[str, str],
    response_dir: Path,
    project_dir: Path,
    timeout_seconds: int,
    max_retries: int,
    video_workers: int,
) -> list[Path]:
    if not segments:
        return []
    workers = max(1, min(video_workers, len(segments)))
    print(f"video generation: {len(segments)} segment(s), workers={workers}", flush=True)
    paths_by_id: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(
                download_video_segment,
                segment,
                defaults,
                image_urls,
                response_dir,
                project_dir,
                timeout_seconds,
                max_retries,
            ): segment
            for segment in segments
        }
        for future in as_completed(futures):
            segment = futures[future]
            path = future.result()
            paths_by_id[segment["id"]] = path
            print(f"video {segment['id']}: ready {path}", flush=True)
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

    image_workers = args.max_workers if args.max_workers is not None else args.image_workers
    video_workers = args.max_workers if args.max_workers is not None else args.video_workers

    image_urls = resolve_image_urls(
        manifest,
        response_dir,
        project_dir,
        args.timeout_seconds,
        image_workers,
    )
    video_defaults = manifest.get("video_defaults", {})
    segment_paths = generate_video_segments(
        manifest["segments"],
        video_defaults,
        image_urls,
        response_dir,
        project_dir,
        args.timeout_seconds,
        args.max_retries,
        video_workers,
    )
    project_slug = manifest.get("project_slug", project_dir.name)
    version = manifest.get("version", "v1")
    output_name = manifest.get("output", f"{project_slug}_{version}_final.mp4")
    final = concat_videos(project_dir, segment_paths, output_name, manifest.get("segments", []))
    print(f"FINAL={final}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
