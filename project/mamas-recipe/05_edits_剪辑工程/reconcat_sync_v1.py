#!/usr/bin/env python3
import json
import subprocess
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
MANIFEST_PATH = PROJECT_DIR / "video_manifest.json"
SEGMENT_DIR = PROJECT_DIR / "04_segments_片段"
EDIT_DIR = PROJECT_DIR / "05_edits_剪辑工程"
OUTPUT_DIR = PROJECT_DIR / "06_outputs_成片"
NORMALIZED_DIR = EDIT_DIR / "normalized_sync_v1"
OUTPUT_PATH = OUTPUT_DIR / "mamas-recipe_v1_final_sync.mp4"


def run(cmd: list[str]) -> None:
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr)


def normalize_segment(src: Path, dst: Path, duration: float) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    d = f"{duration:.6f}"
    vf = (
        "[0:v]setpts=PTS-STARTPTS,"
        "scale=720:1280:force_original_aspect_ratio=decrease,"
        "pad=720:1280:(ow-iw)/2:(oh-ih)/2,"
        "fps=24,format=yuv420p,"
        f"tpad=stop_mode=clone:stop_duration=1,trim=duration={d},"
        "setpts=PTS-STARTPTS[v];"
        "[0:a]aresample=48000:async=1:first_pts=0,"
        "asetpts=PTS-STARTPTS,"
        f"apad=whole_dur={d},atrim=0:{d},"
        "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[a]"
    )
    run(
        [
            "ffmpeg",
            "-y",
            "-nostdin",
            "-fflags",
            "+genpts",
            "-i",
            str(src),
            "-filter_complex",
            vf,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-t",
            d,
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
            str(dst),
        ]
    )


def concat_segments(paths: list[Path]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    concat_list = EDIT_DIR / "concat_sync_v1.txt"
    concat_list.write_text(
        "".join(f"file '{path.resolve()}'\n" for path in paths),
        encoding="utf-8",
    )
    run(
        [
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
            str(OUTPUT_PATH),
        ]
    )


def main() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    normalized_paths = []
    for segment in manifest["segments"]:
        src = PROJECT_DIR / segment["output"]
        dst = NORMALIZED_DIR / f"{segment['id']}_sync.mp4"
        normalize_segment(src, dst, float(segment["duration"]))
        normalized_paths.append(dst)
        print(f"normalized {segment['id']} -> {dst}")
    concat_segments(normalized_paths)
    print(f"FINAL_SYNC={OUTPUT_PATH}")


if __name__ == "__main__":
    main()

