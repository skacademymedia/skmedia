"""Bounded FFmpeg command construction for local diagnostics and worker handoff."""
from pathlib import Path
import subprocess
from sequence_builder import build_manifest, execution_identity

def local_preview_command(*, clips, narration, captions, output, total_frames, ffmpeg="ffmpeg"):
    """Optional local diagnostic. Run with cwd containing the fixed captions.ass name.
    The production qualification uses the generic worker's serial compiler.
    """
    if Path(captions).name != "captions.ass" or len(clips) != 6:
        raise ValueError("Use six prepared clips and the fixed captions.ass name")
    if type(total_frames) is not int or not 0 < total_frames <= 900:
        raise ValueError("Invalid frame bound")
    argv=[ffmpeg,"-nostdin","-hide_banner","-n"]
    for clip in clips:
        argv.extend(["-i",str(Path(clip).resolve(strict=True))])
    argv.extend(["-i",str(Path(narration).resolve(strict=True))])
    graph=";".join(f"[{i}:v]scale=1080:1920:flags=lanczos,setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{i}]" for i in range(6))
    graph+=";"+"".join(f"[v{i}]" for i in range(6))+"concat=n=6:v=1:a=0[v];[v]subtitles=filename=captions.ass,format=yuv420p[out]"
    argv.extend(["-filter_complex",graph,"-map","[out]","-map","6:a:0","-frames:v",str(total_frames),
                 "-c:v","libx264","-preset","medium","-crf","18","-pix_fmt","yuv420p",
                 "-c:a","aac","-b:a","192k","-movflags","+faststart",str(Path(output).resolve())])
    return argv

def run_local_preview(argv, *, working_directory, timeout=900):
    return subprocess.run(argv,cwd=working_directory,check=True,timeout=timeout,
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
