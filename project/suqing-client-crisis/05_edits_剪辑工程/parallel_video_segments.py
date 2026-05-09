#!/usr/bin/env python3
import argparse
import importlib.util
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


SKILL_SCRIPT = Path("/Users/danke/.codex/skills/shipvideo-workflow/scripts/apimart_pipeline.py")
MAX_TASK_SECONDS_DEFAULT = 20 * 60
MAX_RETRIES_DEFAULT = 3


def load_skill_module():
    spec = importlib.util.spec_from_file_location("apimart_pipeline", SKILL_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {SKILL_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load_skill_module()


def load_manifest(project_dir: Path, manifest_name: str) -> dict:
    manifest_path = Path(manifest_name)
    if not manifest_path.is_absolute():
        manifest_path = project_dir / manifest_path
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def load_image_urls(project_dir: Path) -> dict[str, str]:
    path = project_dir / "02_resources_资源" / "api_responses" / "reference_image_urls.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing reference image URL map: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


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
    submit = api.api_request("POST", "https://api.apimart.ai/v1/videos/generations", payload)
    submit_path.write_text(json.dumps(submit, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = submit["data"][0]["task_id"]
    print(f"video {segment['id']}: submitted {task_id}", flush=True)
    return task_id


def generate_segment(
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
        suffix = "" if retry == 0 else f"_retry{retry}"
        task_id = submit_video(segment, defaults, image_urls, response_dir, retry)
        response_path = response_dir / f"video_{segment['id']}{suffix}_task.json"
        try:
            data = api.poll_task(task_id, timeout_seconds, response_path)
            url = api.first_media_url(data, "videos")
            api.download(url, output)
            return output
        except (TimeoutError, RuntimeError) as exc:
            print(f"video {segment['id']}: {exc}", flush=True)
            retry += 1
            if retry > max_retries:
                raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--manifest", default="video_manifest.json")
    parser.add_argument("--env", default=None)
    parser.add_argument("--max-workers", type=int, default=6)
    parser.add_argument("--timeout-seconds", type=int, default=MAX_TASK_SECONDS_DEFAULT)
    parser.add_argument("--max-retries", type=int, default=MAX_RETRIES_DEFAULT)
    args = parser.parse_args()

    project_dir = Path(args.project_dir).expanduser().resolve()
    env_path = Path(args.env).expanduser().resolve() if args.env else project_dir.parent / ".env"
    api.load_env(env_path)
    if not os.environ.get("APIMART_API_KEY"):
        raise RuntimeError("APIMART_API_KEY is missing")

    manifest = load_manifest(project_dir, args.manifest)
    response_dir = project_dir / "02_resources_资源" / "api_responses"
    response_dir.mkdir(parents=True, exist_ok=True)
    image_urls = load_image_urls(project_dir)
    defaults = manifest.get("video_defaults", {})
    segments = manifest["segments"]

    paths_by_id: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
        futures = {
            executor.submit(
                generate_segment,
                segment,
                defaults,
                image_urls,
                response_dir,
                project_dir,
                args.timeout_seconds,
                args.max_retries,
            ): segment
            for segment in segments
        }
        for future in as_completed(futures):
            segment = futures[future]
            path = future.result()
            paths_by_id[segment["id"]] = path
            print(f"video {segment['id']}: ready {path}", flush=True)

    ordered_paths = [paths_by_id[segment["id"]] for segment in segments]
    output_name = manifest.get("output", f"{manifest.get('project_slug', project_dir.name)}_{manifest.get('version', 'v1')}_final.mp4")
    final = api.concat_videos(project_dir, ordered_paths, output_name)
    print(f"FINAL={final}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
