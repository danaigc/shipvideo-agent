#!/usr/bin/env python3
import subprocess
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
VIDEO_IN = PROJECT_DIR / "06_outputs_成片" / "mamas-recipe_v1_final.mp4"
BGM_IN = PROJECT_DIR / "05_edits_剪辑工程" / "audio" / "mamas_recipe_bgm_suno.mp3"
OUT = PROJECT_DIR / "06_outputs_成片" / "mamas-recipe_v1_final_with_bgm.mp4"


def main() -> int:
    if not VIDEO_IN.exists():
        raise FileNotFoundError(VIDEO_IN)
    if not BGM_IN.exists():
        raise FileNotFoundError(BGM_IN)

    # BGM envelope:
    # - silent under opening and two core silence beats
    # - low under dialogue-heavy sections
    # - gentle return around homecoming and fade out at the end
    bgm_volume = (
        "volume='"
        "if(lt(t,25),0,"
        "if(between(t,33,42),0.035,"
        "if(between(t,55,72),0.045,"
        "if(between(t,88,95),0.05,"
        "if(between(t,128,135),0,"
        "if(between(t,135,160),0.035,"
        "if(between(t,172,176),0,"
        "if(gte(t,180),0.07,"
        "0.085))))))))'"
    )
    filter_complex = (
        "[1:a]aresample=48000,aloop=loop=-1:size=9600000,"
        "atrim=0:195.021333,asetpts=PTS-STARTPTS,"
        "afade=t=in:st=25:d=4,"
        "afade=t=out:st=187:d=8,"
        f"{bgm_volume}[bgm];"
        "[0:a]aresample=48000:async=1:first_pts=0,asetpts=PTS-STARTPTS[orig];"
        "[orig][bgm]amix=inputs=2:duration=first:dropout_transition=0,"
        "alimiter=limit=0.95,"
        "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[aout]"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-i",
        str(VIDEO_IN),
        "-i",
        str(BGM_IN),
        "-filter_complex",
        filter_complex,
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(OUT),
    ]
    subprocess.run(cmd, check=True)
    print(f"FINAL_WITH_BGM={OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

