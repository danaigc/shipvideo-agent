#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib import request
from urllib.parse import urlencode


PROJECT_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_DIR.parent / ".env"
RESPONSE_DIR = PROJECT_DIR / "02_resources_资源" / "kie_responses"
AUDIO_DIR = PROJECT_DIR / "05_edits_剪辑工程" / "audio"

BASE_URL = "https://api.kie.ai/api/v1"
TASK_PATH = RESPONSE_DIR / "suno_bgm_task.json"
DETAIL_PATH = RESPONSE_DIR / "suno_bgm_detail.json"
REQUEST_PATH = RESPONSE_DIR / "suno_bgm_request.json"
OUTPUT_PATH = AUDIO_DIR / "mamas_recipe_bgm_suno.mp3"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def api_json(method: str, path: str, payload: dict | None = None) -> dict:
    api_key = os.environ.get("KIE_API_KEY")
    if not api_key:
        raise RuntimeError("KIE_API_KEY is missing")
    data = None
    headers = {"Authorization": f"Bearer {api_key}"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    with request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["curl", "-sSL", url, "-o", str(output)], check=True)


def submit() -> str:
    if TASK_PATH.exists():
        data = json.loads(TASK_PATH.read_text(encoding="utf-8"))
        task_id = data.get("data", {}).get("taskId") if isinstance(data.get("data"), dict) else None
        if data.get("code") == 200 and task_id:
            print(f"reuse task {task_id}")
            return task_id
        TASK_PATH.rename(TASK_PATH.with_suffix(".failed.json"))

    payload = {
        "prompt": (
            "Instrumental cinematic score for a restrained Chinese Mother's Day public service film. "
            "Nostalgic rural warmth, time passing, waiting, and quiet reunion. "
            "Solo piano theme, warm low cello, very subtle erhu long tones only near emotional return, "
            "sparse notes, 60 BPM, minimal arrangement, lots of breathing room."
        ),
        "customMode": True,
        "instrumental": True,
        "model": "V5",
        "style": (
            "Cinematic instrumental, solo piano, warm cello, subtle erhu long tones, "
            "Chinese rural nostalgia, restrained, slow 60 BPM, sparse, emotional but not melodramatic"
        ),
        "title": "Mama's Recipe",
        "negativeTags": "vocals, lyrics, choir, pop drums, dance beat, rock, heavy percussion, violin lead, melodrama",
        "callBackUrl": os.environ.get("KIE_CALLBACK_URL", "https://httpbin.org/post"),
    }
    RESPONSE_DIR.mkdir(parents=True, exist_ok=True)
    REQUEST_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    data = api_json("POST", "/generate", payload)
    TASK_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if data.get("code") != 200:
        raise RuntimeError(f"KIE submit failed: {data}")
    task_id = data["data"]["taskId"]
    print(f"submitted task {task_id}")
    return task_id


def poll(task_id: str, timeout: int = 20 * 60) -> dict:
    start = time.time()
    while True:
        data = api_json("GET", "/generate/record-info?" + urlencode({"taskId": task_id}))
        DETAIL_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        status = data.get("data", {}).get("status")
        print(f"{task_id}: {status}")
        if status == "SUCCESS":
            return data
        if status in {"CREATE_TASK_FAILED", "GENERATE_AUDIO_FAILED", "CALLBACK_EXCEPTION", "SENSITIVE_WORD_ERROR"}:
            raise RuntimeError(f"KIE task ended with {status}: {data}")
        if time.time() - start > timeout:
            raise TimeoutError(f"KIE task exceeded {timeout}s")
        time.sleep(15)


def first_audio_url(detail: dict) -> str:
    tracks = detail.get("data", {}).get("response", {}).get("sunoData") or []
    if not tracks:
        raise KeyError("No sunoData tracks in KIE response")
    return tracks[0]["audioUrl"]


def main() -> int:
    load_env(ENV_PATH)
    task_id = submit()
    detail = poll(task_id)
    audio_url = first_audio_url(detail)
    download(audio_url, OUTPUT_PATH)
    print(f"BGM={OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
