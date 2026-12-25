#!/usr/bin/env python3
"""在 Windows 电脑端把从松果CAM 拉取的原始录屏目录（raw/）高速合成为标准 H.264 + AAC MP4。

- 复用与板端一致的 CLOCK_MONOTONIC 纳秒时间轴重建与双轨响度均衡混音算法；
- 逐帧校验 JPEG 完整性，容忍中途断电导致的残缺尾帧；
- 使用电脑多核 libx264 编码（微信 / 剪映 / 手机 / Windows 100% 原生兼容）。
"""
from __future__ import annotations

import array
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

IDX_STRUCT = struct.Struct("<QII")
TARGET_FPS = 10


def find_ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    if found:
        return found
    ev = Path(r"D:\software\EVCapture\ffmpeg.exe")
    if ev.is_file():
        return str(ev)
    raise FileNotFoundError("未找到 ffmpeg，请安装 ffmpeg 或 imageio-ffmpeg")


def read_idx_entries(idx_path: Path) -> List[Tuple[int, int, int]]:
    if not idx_path.is_file():
        return []
    raw = idx_path.read_bytes()
    step = IDX_STRUCT.size
    entries: List[Tuple[int, int, int]] = []
    for i in range(len(raw) // step):
        pts_ns, offset, length = IDX_STRUCT.unpack_from(raw, i * step)
        if length > 0:
            entries.append((pts_ns, offset, length))
    return entries


def reconstruct_audio_wav(
    pcm_path: Path,
    idx_path: Path,
    out_wav: Path,
    rate: int,
    channels: int,
    start_mono_ns: int,
    total_sec: float,
) -> Tuple[bool, float]:
    entries = read_idx_entries(idx_path)
    if not entries or not pcm_path.is_file():
        return False, 0.0

    bytes_per_frame = max(1, channels) * 2
    total_frames = max(int(round(total_sec * rate)), rate // 2)
    gap_threshold = int(rate * 0.12)
    written_frames = 0
    chunk_rms_list: List[float] = []

    def _write_silence(wf: wave.Wave_write, frames: int) -> None:
        if frames <= 0:
            return
        block = b"\x00" * (min(frames, rate) * bytes_per_frame)
        rem = frames
        while rem > 0:
            take = min(rem, rate)
            wf.writeframesraw(block if take == rate else b"\x00" * (take * bytes_per_frame))
            rem -= take

    with open(pcm_path, "rb") as pf, wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)

        for pts_ns, offset, length in entries:
            usable = (length // bytes_per_frame) * bytes_per_frame
            if usable <= 0:
                continue
            pf.seek(offset)
            data = pf.read(usable)
            n_frames = len(data) // bytes_per_frame
            if n_frames <= 0:
                continue
            data = data[: n_frames * bytes_per_frame]

            end_frame = int((pts_ns - start_mono_ns) * rate / 1_000_000_000)
            expected_start = max(0, end_frame - n_frames)

            if written_frames == 0:
                if expected_start > 0:
                    _write_silence(wf, expected_start)
                    written_frames = expected_start
            else:
                gap = expected_start - written_frames
                if gap > gap_threshold:
                    _write_silence(wf, gap)
                    written_frames += gap

            wf.writeframesraw(data)
            written_frames += n_frames

            samples = array.array("h")
            samples.frombytes(data)
            if sys.byteorder != "little":
                samples.byteswap()
            step = 4 if len(samples) >= 64 else 1
            sq = 0.0
            cnt = 0
            for i in range(0, len(samples), step):
                v = samples[i] / 32768.0
                sq += v * v
                cnt += 1
            if cnt > 0:
                rms = math.sqrt(sq / cnt)
                if rms > 0.002:
                    chunk_rms_list.append(rms)

        if written_frames < total_frames:
            _write_silence(wf, total_frames - written_frames)

    if not chunk_rms_list:
        return True, 0.0
    chunk_rms_list.sort()
    p90 = chunk_rms_list[min(len(chunk_rms_list) - 1, int(len(chunk_rms_list) * 0.90))]
    return True, p90


def _soft_gain(rms_p90: float, target_rms: float, max_gain: float) -> float:
    if rms_p90 <= 0.0015:
        return 1.0
    return round(max(0.8, min(max_gain, target_rms / rms_p90)), 2)


def build_mixed_audio(ffmpeg: str, raw_dir: Path, out_wav: Path, start_mono_ns: int, total_sec: float) -> bool:
    audio_meta = {}
    am_path = raw_dir / "audio_meta.json"
    if am_path.is_file():
        try:
            audio_meta = json.loads(am_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    mic_rate = int(audio_meta.get("mic_rate", 16000) or 16000)
    mic_ch = int(audio_meta.get("mic_channels", 1) or 1)
    ai_rate = int(audio_meta.get("ai_rate", 48000) or 48000)
    ai_ch = int(audio_meta.get("ai_channels", 1) or 1)

    mic_wav = raw_dir / "mic_aligned.wav"
    ai_wav = raw_dir / "ai_aligned.wav"

    has_mic, mic_rms = reconstruct_audio_wav(
        raw_dir / "mic.pcm", raw_dir / "mic.idx", mic_wav, mic_rate, mic_ch, start_mono_ns, total_sec
    )
    has_ai, ai_rms = reconstruct_audio_wav(
        raw_dir / "ai.pcm", raw_dir / "ai.idx", ai_wav, ai_rate, ai_ch, start_mono_ns, total_sec
    )

    mic_gain = _soft_gain(mic_rms, 0.12, 5.0)
    ai_gain = _soft_gain(ai_rms, 0.14, 12.0)

    if has_mic and has_ai:
        fc = (
            f"[0:a]aresample=48000,pan=mono|c0=c0,volume={mic_gain}[m];"
            f"[1:a]aresample=48000,pan=mono|c0=c0,volume={ai_gain}[a];"
            f"[m][a]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.92:attack=5:release=50[out]"
        )
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mic_wav), "-i", str(ai_wav),
            "-filter_complex", fc, "-map", "[out]",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
        ]
    elif has_mic:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mic_wav),
            "-af", f"aresample=48000,pan=mono|c0=c0,volume={mic_gain},alimiter=limit=0.92",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
        ]
    elif has_ai:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(ai_wav),
            "-af", f"aresample=48000,pan=mono|c0=c0,volume={ai_gain},alimiter=limit=0.92",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
        ]
    else:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
            "-t", f"{total_sec:.3f}",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
        ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        print(f"  [audio err] {res.stderr.decode('utf-8', 'ignore')}", flush=True)
        return False
    return out_wav.is_file() and out_wav.stat().st_size > 44


def mux_stream_h264(
    ffmpeg: str,
    mjpg_path: Path,
    idx_path: Path,
    audio_wav: Path,
    out_mp4: Path,
    start_mono_ns: int,
    total_sec: float,
    fps: int = TARGET_FPS,
) -> bool:
    entries = read_idx_entries(idx_path)
    if not entries or not mjpg_path.is_file():
        return False

    tmp_mp4 = out_mp4.with_name(out_mp4.stem + ".tmp.mp4")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "mjpeg", "-framerate", str(fps), "-i", "pipe:0",
        "-i", str(audio_wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart",
        str(tmp_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    total_frames = max(1, int(round(total_sec * fps)))
    frame_ns = int(1_000_000_000 // fps)
    cur_idx = 0
    cached_idx = -1
    cached_jpg = b""

    with open(mjpg_path, "rb") as mf:
        # 先预读第一帧合法 JPEG 作为兜底，防止首帧残缺
        for _pts, off, ln in entries[:10]:
            mf.seek(off)
            cand = mf.read(ln)
            if len(cand) > 100 and cand[:2] == b"\xff\xd8" and cand[-2:] == b"\xff\xd9":
                cached_jpg = cand
                break

        try:
            for fno in range(total_frames):
                target_ns = start_mono_ns + fno * frame_ns
                while (cur_idx + 1) < len(entries) and entries[cur_idx + 1][0] <= target_ns:
                    cur_idx += 1
                if cur_idx != cached_idx:
                    _pts, offset, length = entries[cur_idx]
                    mf.seek(offset)
                    jpg = mf.read(length)
                    if len(jpg) > 100 and jpg[:2] == b"\xff\xd8" and jpg[-2:] == b"\xff\xd9":
                        cached_jpg = jpg
                        cached_idx = cur_idx
                if cached_jpg:
                    proc.stdin.write(cached_jpg)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            try:
                proc.stdin.close()
            except OSError:
                pass

    err = proc.stderr.read().decode("utf-8", "ignore") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0 or not tmp_mp4.is_file() or tmp_mp4.stat().st_size < 1024:
        print(f"  [video err] {out_mp4.name} rc={rc}: {err}", flush=True)
        if tmp_mp4.exists():
            tmp_mp4.unlink()
        return False

    os.replace(tmp_mp4, out_mp4)
    return True


def process_all(root: Path, remove_raw: bool = True) -> None:
    ffmpeg = find_ffmpeg()
    print(f"Using ffmpeg: {ffmpeg}", flush=True)
    for d in sorted(root.glob("rec_*")):
        if not d.is_dir():
            continue
        raw_dir = d / "raw"
        if not raw_dir.is_dir():
            continue

        # 清理上次板端中断残留的 .tmp.mp4
        for tmpf in d.glob("*.tmp.mp4"):
            try:
                tmpf.unlink()
            except OSError:
                pass

        meta_path = d / "meta.json"
        meta = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        all_pts: List[int] = []
        for idx_name in ("screen.idx", "camera.idx", "mic.idx", "ai.idx"):
            ents = read_idx_entries(raw_dir / idx_name)
            if ents:
                all_pts.append(ents[0][0])
                all_pts.append(ents[-1][0])

        start_ns = int(meta.get("start_mono_ns") or 0)
        stop_ns = int(meta.get("stop_mono_ns") or 0)
        if not start_ns and all_pts:
            start_ns = min(all_pts)
        if all_pts:
            stop_ns = max(stop_ns, max(all_pts))
        if not start_ns or stop_ns <= start_ns:
            print(f"[SKIP] {d.name}: no valid frames/audio", flush=True)
            continue

        total_sec = max(0.5, (stop_ns - start_ns) / 1e9)
        print(f"[MUX] {d.name} ({total_sec:.1f}s) ...", flush=True)
        audio_mix = d / "audio_mix.wav"
        ok_audio = build_mixed_audio(ffmpeg, raw_dir, audio_mix, start_ns, total_sec)
        outputs: List[str] = []
        if ok_audio:
            outputs.append("audio_mix.wav")
            if (raw_dir / "screen.idx").is_file():
                if mux_stream_h264(
                    ffmpeg, raw_dir / "screen.mjpg", raw_dir / "screen.idx",
                    audio_mix, d / "screen_with_audio.mp4", start_ns, total_sec
                ):
                    outputs.append("screen_with_audio.mp4")
            if (raw_dir / "camera.idx").is_file():
                if mux_stream_h264(
                    ffmpeg, raw_dir / "camera.mjpg", raw_dir / "camera.idx",
                    audio_mix, d / "camera_with_audio.mp4", start_ns, total_sec
                ):
                    outputs.append("camera_with_audio.mp4")

        if "screen_with_audio.mp4" in outputs or "camera_with_audio.mp4" in outputs:
            meta["status"] = "ready"
            meta["duration_sec"] = round(total_sec, 1)
            meta["outputs"] = outputs
            meta["muxed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            meta.pop("error", None)
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            if remove_raw:
                shutil.rmtree(raw_dir, ignore_errors=True)
            print(f"  OK {d.name} -> {outputs}", flush=True)
        else:
            print(f"  FAIL {d.name}", flush=True)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"d:\study\CAM\recordings")
    process_all(target, remove_raw=("--keep-raw" not in sys.argv))
