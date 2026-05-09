#!/usr/bin/env python3
import json
import os
import sys
import subprocess
import time
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = PROJECT_DIR.parent
RESP_DIR = PROJECT_DIR / "02_resources_资源" / "api_responses"
SEG_DIR = PROJECT_DIR / "04_segments_片段"
OUT_DIR = PROJECT_DIR / "06_outputs_成片"
ENV_FILE = ROOT_DIR / ".env"
MAX_TASK_SECONDS = 20 * 60
MAX_RETRIES = 3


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


def first_url_from_task(name: str, kind: str = "image") -> str:
    path = RESP_DIR / f"{kind}_{name}_task.json"
    if not path.exists():
        raise FileNotFoundError(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    result = data["data"]["result"]
    if "images" in result:
        url = result["images"][0]["url"]
    elif "videos" in result:
        url = result["videos"][0]["url"]
    else:
        raise KeyError(f"No images/videos in {path}")
    if isinstance(url, list):
        return url[0]
    return url


def result_video_url(data: dict) -> str:
    result = data.get("data", {}).get("result", {})
    videos = result.get("videos") or []
    if not videos:
        raise KeyError(f"No result.videos in task response: {json.dumps(data, ensure_ascii=False)[:500]}")
    url = videos[0].get("url") or videos[0].get("video_url")
    if isinstance(url, list):
        return url[0]
    if isinstance(url, str):
        return url
    raise KeyError(f"No video URL in task response: {json.dumps(data, ensure_ascii=False)[:500]}")


def download(url: str, path: Path) -> None:
    result = subprocess.run(["curl", "-sSL", url, "-o", str(path)], text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"download failed for {url}: {result.stderr}")


def build_segments(image_urls: dict[str, str]) -> list[dict]:
    common = (
        "影视写实风格，竖屏9:16，真实生活流，克制表演。中文台词，无字幕，无背景音乐，"
        "只保留真实环境音和人物同期声。严格保持参考图中人物面部、身形、服装和表演状态一致。"
    )
    return [
        {
            "id": "S01",
            "duration": 13,
            "images": ["char_daughter_v1", "scene_city_night_v1"],
            "prompt": common
            + "夜晚城市街边，女儿走路接妈妈电话。[00:00-00:05]近景手持跟拍，女儿疲惫皱眉，电话里妈妈说：明天你别赶回来，路上累。早饭别老不吃，外套也…… "
            + "[00:05-00:08]女儿打断，语速快：知道了知道了，别说了，我忙着呢。 "
            + "[00:08-00:13]朋友画外音：又是你妈？女儿按灭手机，低声抱怨：嗯。我妈真的好烦。手机锁屏声后环境变闷。",
        },
        {
            "id": "S02",
            "duration": 7,
            "images": ["char_mom_v1", "scene_mom_bedroom_v1"],
            "prompt": common
            + "清晨妈妈卧室，闹钟显示05:30，女儿意识醒在妈妈身体里。[00:00-00:02]闹钟特写，一只粗糙的手按掉闹钟。 "
            + "[00:02-00:05]妈妈猛地坐起，低头看手、摸脸，呼吸急促。 [00:05-00:07]镜子反射中看见妈妈的脸，低声说：……我怎么成我妈了？",
        },
        {
            "id": "S03",
            "duration": 12,
            "images": ["char_mom_v1", "char_father_v1", "scene_home_kitchen_v1"],
            "prompt": common
            + "清晨普通家庭厨房，妈妈身体里的女儿手忙脚乱。[00:00-00:04]快切：煮粥、煎蛋、找酱油、回工作消息、看老人吃药提醒。 "
            + "[00:04-00:08]爸爸在柜门前问：酱油放哪儿啊？妈妈小声崩溃：你在这个家住二十多年了…… "
            + "[00:08-00:12]她压住火气继续盛粥，指向柜子说：左边第二个柜子。",
        },
        {
            "id": "S04",
            "duration": 11,
            "images": ["char_mom_v1", "char_father_v1", "scene_home_kitchen_v1"],
            "prompt": common
            + "清晨餐桌，家人匆匆离开，妈妈独自收拾。[00:00-00:04]中景固定，妈妈端碗站着，爸爸背影出门说：我先走了啊，碗你放着。 "
            + "[00:04-00:08]门关上，屋子从嘈杂变安静，锅盖轻响。 [00:08-00:11]特写半碗饭和冷菜，妈妈的手把碗一个个摞起，没有抱怨。",
        },
        {
            "id": "S05",
            "duration": 11,
            "images": ["char_mom_v1", "scene_home_kitchen_v1", "prop_leftover_rice_v1"],
            "prompt": common
            + "中午厨房小桌，妈妈一个人吃剩饭。[00:00-00:04]固定中近景，妈妈把半碗冷饭和冷菜倒进碗里，站着吃两口。 "
            + "[00:04-00:08]手机亮起，屏幕内显示朋友圈：终于躲开我妈了，耳根清净。她筷子停住，眼神暗下去。 "
            + "[00:08-00:11]她按灭手机，继续低头吃一口，不哭，只把话咽回去。",
        },
        {
            "id": "S06",
            "duration": 13,
            "images": ["char_mom_v1", "char_pharmacist_v1", "scene_pharmacy_v1", "prop_waist_medicine_v1"],
            "prompt": common
            + "社区药店，妈妈扶腰买药。[00:00-00:04]中景，妈妈熟练指向腰药，动作很轻。 "
            + "[00:04-00:09]药剂师把药放进袋子，平常口吻说：阿姨，这腰药你都买三年了，还是去医院看看吧。妈妈愣住：三年？ "
            + "[00:09-00:13]手部特写，妈妈攥紧药袋。药剂师说：你以前总说，家里离不开人。",
        },
        {
            "id": "S07",
            "duration": 13,
            "images": ["char_mom_v1", "char_daughter_v1", "scene_home_kitchen_v1"],
            "prompt": common
            + "夜晚厨房冷光，妈妈身体里的女儿打给自己。[00:00-00:04]妈妈站在水池前，手机拨号界面亮着，犹豫后按下拨号。 "
            + "[00:04-00:09]侧脸特写，电话里传来女儿不耐烦声音：知道了知道了，别说了，我真的很烦。 "
            + "[00:09-00:13]电话被挂断，水龙头没关，妈妈站着不动，水声盖过呼吸。",
        },
        {
            "id": "S08",
            "duration": 8,
            "images": ["char_daughter_v1", "scene_daughter_bedroom_v1"],
            "prompt": common
            + "母亲节早晨，女儿从梦中回到自己身体。[00:00-00:03]黑场转闹钟或手机特写，屏幕亮起。 "
            + "[00:03-00:06]女儿猛地坐起，看自己的手和房间，确认回来了，眼眶发紧但不哭。 "
            + "[00:06-00:08]她听见门外厨房锅铲声，慢慢抬头，安静愧疚。",
        },
        {
            "id": "S09",
            "duration": 10,
            "images": ["char_mom_v1", "char_daughter_v1", "scene_home_kitchen_v1"],
            "prompt": common
            + "清晨厨房结尾，禁止正面大哭，禁止跪下，禁止口号式表达。[00:00-00:03]背影中景，妈妈在灶台前忙，女儿从门口慢慢走近。 "
            + "[00:03-00:06]女儿从背后轻轻抱住妈妈，很轻地说：妈，今天我做饭。妈妈身体僵住。 "
            + "[00:06-00:10]妈妈侧背影近景，低头关火，嘴上说：神经病啊你，锅还开着呢。她借擦灶台偷偷擦眼角，女儿接过锅铲。",
        },
    ]


def submit_segment(segment: dict, image_urls: dict[str, str], retry: int = 0) -> str:
    suffix = "" if retry == 0 else f"_retry{retry}"
    request_path = RESP_DIR / f"video_{segment['id']}_v1{suffix}_request.json"
    submit_path = RESP_DIR / f"video_{segment['id']}_v1{suffix}_submit.json"
    if submit_path.exists():
        data = json.loads(submit_path.read_text(encoding="utf-8"))
        task_id = data["data"][0]["task_id"]
        print(f"{segment['id']}: reuse task {task_id}", flush=True)
        return task_id
    payload = {
        "model": "doubao-seedance-2.0",
        "prompt": segment["prompt"],
        "image_urls": [image_urls[name] for name in segment["images"]],
        "duration": segment["duration"],
        "size": "9:16",
        "resolution": "720p",
        "generate_audio": True,
        "return_last_frame": segment["id"] != "S09",
    }
    request_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    data = api_request("POST", "https://api.apimart.ai/v1/videos/generations", payload)
    submit_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = data["data"][0]["task_id"]
    print(f"{segment['id']}: submitted {task_id}", flush=True)
    return task_id


def poll_and_download(segment: dict, task_id: str, retry: int = 0) -> Path:
    suffix = "" if retry == 0 else f"_retry{retry}"
    output = SEG_DIR / f"{segment['id']}_v1.mp4"
    result_path = RESP_DIR / f"video_{segment['id']}_v1{suffix}_task.json"
    if output.exists() and output.stat().st_size > 1024:
        print(f"{segment['id']}: existing {output.name}", flush=True)
        return output
    while True:
        data = api_request("GET", f"https://api.apimart.ai/v1/tasks/{task_id}?language=zh")
        status = data.get("data", {}).get("status")
        progress = data.get("data", {}).get("progress")
        created = data.get("data", {}).get("created") or int(time.time())
        age = int(time.time()) - int(created)
        print(f"{segment['id']}: {status} {progress}% age={age}s", flush=True)
        if status == "completed":
            result_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            download(result_video_url(data), output)
            print(f"{segment['id']}: downloaded {output.name}", flush=True)
            return output
        if status in {"failed", "cancelled"}:
            result_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            raise RuntimeError(f"{segment['id']} ended with {status}: {json.dumps(data, ensure_ascii=False)[:1000]}")
        if age > MAX_TASK_SECONDS:
            result_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            raise TimeoutError(f"{segment['id']} exceeded {MAX_TASK_SECONDS}s; retry with a new task")
        time.sleep(10)


def concat_videos(paths: list[Path]) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    concat_list = PROJECT_DIR / "05_edits_剪辑工程" / "concat_v1.txt"
    concat_list.write_text(
        "".join(f"file '{path.resolve()}'\n" for path in paths),
        encoding="utf-8",
    )
    output = OUT_DIR / "mothers-day-hidden-corners_v1_preview.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c",
        "copy",
        str(output),
    ]
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        fallback = OUT_DIR / "mothers-day-hidden-corners_v1_preview_reencoded.mp4"
        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-vf",
            "scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2",
            "-r",
            "24",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(fallback),
        ]
        result = subprocess.run(cmd, text=True, capture_output=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        return fallback
    return output


def main() -> int:
    load_env(ENV_FILE)
    RESP_DIR.mkdir(parents=True, exist_ok=True)
    SEG_DIR.mkdir(parents=True, exist_ok=True)

    image_keys = [
        "char_mom_v1",
        "char_daughter_v1",
        "char_father_v1",
        "char_pharmacist_v1",
        "scene_city_night_v1",
        "scene_mom_bedroom_v1",
        "scene_home_kitchen_v1",
        "scene_pharmacy_v1",
        "scene_daughter_bedroom_v1",
        "prop_leftover_rice_v1",
        "prop_waist_medicine_v1",
    ]
    image_urls = {key: first_url_from_task(key) for key in image_keys}
    (RESP_DIR / "reference_image_urls_v1.json").write_text(
        json.dumps(image_urls, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    segments = build_segments(image_urls)
    tasks = {segment["id"]: submit_segment(segment, image_urls) for segment in segments}
    (RESP_DIR / "video_generation_tasks_v1.json").write_text(
        json.dumps(tasks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    outputs = []
    for segment in segments:
        retry = 0
        task_id = tasks[segment["id"]]
        while True:
            try:
                outputs.append(poll_and_download(segment, task_id, retry))
                break
            except TimeoutError as exc:
                print(str(exc), flush=True)
                retry += 1
                if retry > MAX_RETRIES:
                    raise
                task_id = submit_segment(segment, image_urls, retry)
    final = concat_videos(outputs)
    print(f"FINAL={final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
