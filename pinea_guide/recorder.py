#!/usr/bin/env python3
"""松果汪导盲 — 板端原生录屏会话管理与精确时间轴离线合成器。

录制产物存储在松果CAM 本地 /root/pinea_recordings/rec_YYYYMMDD_HHMMSS/：
- screen_with_audio.mp4 : 640x480 像素级原生屏幕（零反光）+ 你说话声 + AI 播报声
- camera_with_audio.mp4 : 512x384 独立摄像头大画面 + 同一份双轨混音（方便剪辑双画面）
- audio_mix.wav         : 48kHz 平衡混音音轨（人声 + AI 声音）
- meta.json             : 录制元信息与状态

设计原则：
1. 录制期间仅写轻量 JPEG 帧和无阻塞环形缓冲 PCM，绝不与 O5 实时音频抢 CPU。
2. 停止录屏或退出应用时，拉起低优先级（nice 19）独立子进程调用 ffmpeg 合成 MP4，
   不触碰 AX630C 多媒体内核驱动，完全隔离摄像头/显示句柄生命周期。
3. 四条轨道共享 Linux CLOCK_MONOTONIC 纳秒基准时钟，即使录屏中途 O5 重启或切换蓝牙，
   合成器仍自动补齐静音与帧间隔，保持音画同步。
"""
from __future__ import annotations

import argparse
import array
import fcntl
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config import (  # noqa: E402
    REC_ACTIVE_SHM,
    REC_MUX_LOG_PATH,
    RECORDINGS_DIR,
    load_settings,
)

IDX_STRUCT = struct.Struct("<QII")
MUX_LOCK_PATH = Path("/tmp/pinea_rec_mux.lock")
MIN_FREE_GB = 0.5
TARGET_FPS = 10


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def get_disk_free_gb(path: Path = RECORDINGS_DIR) -> float:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        st = os.statvfs(probe)
        return round((st.f_bavail * st.f_frsize) / (1024 ** 3), 2)
    except OSError:
        return 0.0


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _fmt_duration(sec: float) -> str:
    s = max(0, int(round(sec)))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _valid_rec_id(rec_id: str) -> bool:
    if not rec_id or "/" in rec_id or "\\" in rec_id or ".." in rec_id:
        return False
    return rec_id.startswith("rec_")


# ==================== 离线时间轴精确重建与混音合成 ====================

def _read_idx_entries(idx_path: Path) -> List[Tuple[int, int, int]]:
    if not idx_path.is_file():
        return []
    entries: List[Tuple[int, int, int]] = []
    try:
        raw = idx_path.read_bytes()
    except OSError:
        return []
    step = IDX_STRUCT.size
    n = len(raw) // step
    for i in range(n):
        pts_ns, offset, length = IDX_STRUCT.unpack_from(raw, i * step)
        if length > 0:
            entries.append((pts_ns, offset, length))
    return entries


def _reconstruct_audio_wav(
    pcm_path: Path,
    idx_path: Path,
    out_wav: Path,
    rate: int,
    channels: int,
    start_mono_ns: int,
    total_sec: float,
) -> Tuple[bool, float]:
    """按单调时钟索引将 PCM 包精确铺回恒定时间轴，自动补齐开头与中断空缺静音。

    返回 (是否有真实音频数据, 有效语音段 90 分位 RMS 线性值[0..1])。
    """
    entries = _read_idx_entries(idx_path)
    if not entries or not pcm_path.is_file():
        return False, 0.0

    bytes_per_frame = max(1, channels) * 2
    total_frames = max(int(round(total_sec * rate)), rate // 2)
    gap_threshold = int(rate * 0.12)  # 超过 120ms 的空洞补静音；小于 120ms 紧接避免咔哒声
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
            if len(data) < bytes_per_frame:
                continue
            n_frames = len(data) // bytes_per_frame
            data = data[: n_frames * bytes_per_frame]

            # pts_ns 是该包刚写完的时刻，回推该包起始样本位置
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

            # 轻量抽样估算有效语音电平（步进 4 个样本，极快）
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
                if rms > 0.002:  # 约 -54 dBFS 以上视为有效声音
                    chunk_rms_list.append(rms)

        if written_frames < total_frames:
            _write_silence(wf, total_frames - written_frames)

    if not chunk_rms_list:
        return True, 0.0
    chunk_rms_list.sort()
    p90 = chunk_rms_list[min(len(chunk_rms_list) - 1, int(len(chunk_rms_list) * 0.90))]
    return True, p90


def _compute_soft_gain(rms_p90: float, target_rms: float, max_gain: float) -> float:
    if rms_p90 <= 0.0015:
        return 1.0
    gain = target_rms / rms_p90
    return round(max(0.8, min(max_gain, gain)), 2)


def _build_mixed_audio(
    raw_dir: Path,
    out_wav: Path,
    start_mono_ns: int,
    total_sec: float,
) -> bool:
    audio_meta = _read_json(raw_dir / "audio_meta.json")
    mic_rate = int(audio_meta.get("mic_rate", 16000) or 16000)
    mic_ch = int(audio_meta.get("mic_channels", 1) or 1)
    ai_rate = int(audio_meta.get("ai_rate", 48000) or 48000)
    ai_ch = int(audio_meta.get("ai_channels", 1) or 1)

    mic_wav = raw_dir / "mic_aligned.wav"
    ai_wav = raw_dir / "ai_aligned.wav"

    has_mic, mic_rms = _reconstruct_audio_wav(
        raw_dir / "mic.pcm", raw_dir / "mic.idx", mic_wav,
        mic_rate, mic_ch, start_mono_ns, total_sec,
    )
    has_ai, ai_rms = _reconstruct_audio_wav(
        raw_dir / "ai.pcm", raw_dir / "ai.idx", ai_wav,
        ai_rate, ai_ch, start_mono_ns, total_sec,
    )

    # 目标有效电平约 -18 dBFS (0.125)：外放音量 20~30% 时 AI 轨会自动平滑提亮，人声也清晰自然
    mic_gain = _compute_soft_gain(mic_rms, target_rms=0.12, max_gain=5.0)
    ai_gain = _compute_soft_gain(ai_rms, target_rms=0.14, max_gain=12.0)

    ffmpeg = shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg"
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
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ]
    elif has_mic:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mic_wav),
            "-af", f"aresample=48000,pan=mono|c0=c0,volume={mic_gain},alimiter=limit=0.92",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ]
    elif has_ai:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(ai_wav),
            "-af", f"aresample=48000,pan=mono|c0=c0,volume={ai_gain},alimiter=limit=0.92",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ]
    else:
        # 尚无任何音频轨道时补静音音轨，确保视频依然能正常封装为 MP4
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono",
            "-t", f"{total_sec:.3f}",
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ]

    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        print(f"[recorder] audio mix failed: {res.stderr.decode('utf-8', 'ignore')}", file=sys.stderr, flush=True)
        return False
    return out_wav.is_file() and out_wav.stat().st_size > 44


def _mux_mjpg_stream_with_audio(
    mjpg_path: Path,
    idx_path: Path,
    audio_wav: Path,
    out_mp4: Path,
    start_mono_ns: int,
    total_sec: float,
    fps: int = TARGET_FPS,
    qscale: int = 4,
) -> bool:
    """按单调时间戳以恒定帧率 (CFR) 流式喂给 ffmpeg 合成 MP4，不落盘散碎图片文件。"""
    entries = _read_idx_entries(idx_path)
    if not entries or not mjpg_path.is_file():
        return False

    ffmpeg = shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg"
    tmp_mp4 = out_mp4.with_name(out_mp4.stem + ".tmp.mp4")
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-threads", "1",
        "-f", "mjpeg", "-framerate", str(fps), "-i", "pipe:0",
        "-i", str(audio_wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "mpeg4", "-q:v", str(qscale), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart",
        str(tmp_mp4),
    ]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None

    total_frames = max(1, int(round(total_sec * fps)))
    frame_ns = int(1_000_000_000 // fps)
    cur_idx = 0
    cached_idx = -1
    cached_jpg = b""

    try:
        with open(mjpg_path, "rb") as mf:
            for fno in range(total_frames):
                target_ns = start_mono_ns + fno * frame_ns
                while (cur_idx + 1) < len(entries) and entries[cur_idx + 1][0] <= target_ns:
                    cur_idx += 1
                if cur_idx != cached_idx:
                    _pts, offset, length = entries[cur_idx]
                    mf.seek(offset)
                    jpg = mf.read(length)
                    if jpg:
                        cached_jpg = jpg
                        cached_idx = cur_idx
                if cached_jpg:
                    proc.stdin.write(cached_jpg)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    except OSError:
        try:
            proc.stdin.close()
        except OSError:
            pass

    stderr = proc.stderr.read().decode("utf-8", "ignore") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0 or not tmp_mp4.is_file() or tmp_mp4.stat().st_size < 1024:
        print(f"[recorder] mux {out_mp4.name} failed (rc={rc}): {stderr}", file=sys.stderr, flush=True)
        try:
            if tmp_mp4.exists():
                tmp_mp4.unlink()
        except OSError:
            pass
        return False

    os.replace(tmp_mp4, out_mp4)
    return True


def mux_session(session_dir: Path, keep_raw: bool = False) -> bool:
    """将一次录制的 raw 轨道合成为 screen_with_audio.mp4 + camera_with_audio.mp4 + audio_mix.wav。"""
    try:
        os.nice(19)
    except OSError:
        pass

    meta_path = session_dir / "meta.json"
    raw_dir = session_dir / "raw"
    if not raw_dir.is_dir():
        return False

    # 串行锁：防止同时跑多个 ffmpeg 抢双核 CPU
    MUX_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_fp = open(MUX_LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
        meta = _read_json(meta_path)
        meta["status"] = "muxing"
        _write_json(meta_path, meta)

        # 确定基准起止单调时间（容忍异常断电无 stop_mono_ns 的情况）
        all_pts: List[int] = []
        for idx_name in ("screen.idx", "camera.idx", "mic.idx", "ai.idx"):
            ents = _read_idx_entries(raw_dir / idx_name)
            if ents:
                all_pts.append(ents[0][0])
                all_pts.append(ents[-1][0])

        start_mono_ns = int(meta.get("start_mono_ns") or 0)
        stop_mono_ns = int(meta.get("stop_mono_ns") or 0)
        if not start_mono_ns and all_pts:
            start_mono_ns = min(all_pts)
        if all_pts:
            max_pts = max(all_pts)
            if stop_mono_ns < max_pts:
                stop_mono_ns = max_pts
        if not start_mono_ns or stop_mono_ns <= start_mono_ns:
            meta["status"] = "empty"
            meta["error"] = "录制时长过短，未捕获到有效帧或音频"
            _write_json(meta_path, meta)
            return False

        total_sec = max(0.5, (stop_mono_ns - start_mono_ns) / 1_000_000_000.0)
        audio_mix = session_dir / "audio_mix.wav"
        ok_audio = _build_mixed_audio(raw_dir, audio_mix, start_mono_ns, total_sec)

        outputs: List[str] = []
        if ok_audio:
            outputs.append("audio_mix.wav")

            screen_mp4 = session_dir / "screen_with_audio.mp4"
            if _mux_mjpg_stream_with_audio(
                raw_dir / "screen.mjpg", raw_dir / "screen.idx",
                audio_mix, screen_mp4, start_mono_ns, total_sec, fps=TARGET_FPS, qscale=4,
            ):
                outputs.append("screen_with_audio.mp4")

            camera_mp4 = session_dir / "camera_with_audio.mp4"
            if (raw_dir / "camera.idx").is_file():
                if _mux_mjpg_stream_with_audio(
                    raw_dir / "camera.mjpg", raw_dir / "camera.idx",
                    audio_mix, camera_mp4, start_mono_ns, total_sec, fps=TARGET_FPS, qscale=4,
                ):
                    outputs.append("camera_with_audio.mp4")

        if "screen_with_audio.mp4" in outputs or "camera_with_audio.mp4" in outputs:
            meta["status"] = "ready"
            meta["duration_sec"] = round(total_sec, 1)
            meta["outputs"] = outputs
            meta["muxed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            meta.pop("error", None)
            _write_json(meta_path, meta)
            if not keep_raw:
                shutil.rmtree(raw_dir, ignore_errors=True)
            print(
                f"[recorder] mux ok: {session_dir.name} ({total_sec:.1f}s) -> {outputs}",
                flush=True,
            )
            return True

        meta["status"] = "error"
        meta["duration_sec"] = round(total_sec, 1)
        meta["error"] = "合成失败，已保留原始数据在 raw/"
        _write_json(meta_path, meta)
        return False
    finally:
        try:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fp.close()


# ==================== 主进程使用的录屏会话管理器 ====================

class RecordingManager:
    """控制本机录屏启停、状态刷新、后台合成与录像列表管理。"""

    def __init__(self, store) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._active_dir: Optional[Path] = None
        self._active_id: str = ""
        self._start_mono: float = 0.0
        self._start_mono_ns: int = 0
        self._mux_procs: List[subprocess.Popen] = []
        self._last_refresh: float = 0.0

        # 清理异常残留的录制开关文件
        try:
            if REC_ACTIVE_SHM.exists():
                REC_ACTIVE_SHM.unlink()
        except OSError:
            pass
        try:
            RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.refresh_status(force=True)

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._active_dir is not None

    def start_recording(self, source: str = "manual") -> Tuple[bool, str]:
        with self._lock:
            if self._active_dir is not None:
                return True, "正在录屏中"

            free_gb = get_disk_free_gb(RECORDINGS_DIR)
            if free_gb < MIN_FREE_GB:
                msg = f"存储空间不足（仅剩 {free_gb:.2f} GB）"
                self.store.update_recording(active=False, message=msg, disk_free_gb=free_gb)
                return False, msg

            settings = load_settings()
            record_cam = bool(settings.get("record_camera", True))
            rec_id = "rec_" + datetime.now().strftime("%Y%m%d_%H%M%S")
            session_dir = RECORDINGS_DIR / rec_id
            raw_dir = session_dir / "raw"
            try:
                raw_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                msg = f"创建录像目录失败: {exc}"
                self.store.update_recording(active=False, message=msg)
                return False, msg

            start_mono = time.monotonic()
            start_mono_ns = time.monotonic_ns()
            meta = {
                "id": rec_id,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": source,
                "status": "recording",
                "record_camera": record_cam,
                "start_mono_ns": start_mono_ns,
                "stop_mono_ns": 0,
                "duration_sec": 0.0,
                "outputs": [],
            }
            _write_json(session_dir / "meta.json", meta)

            shm_text = f"{raw_dir}\n{start_mono_ns}\ncam={'1' if record_cam else '0'}\n"
            _atomic_write_text(REC_ACTIVE_SHM, shm_text)

            self._active_dir = session_dir
            self._active_id = rec_id
            self._start_mono = start_mono
            self._start_mono_ns = start_mono_ns

        self.store.update_recording(
            active=True,
            rec_id=rec_id,
            elapsed=0,
            message="正在录屏（屏幕+摄像头+双轨声音）",
            disk_free_gb=free_gb,
        )
        return True, f"已开始录屏 ({rec_id})"

    def stop_recording(self, detach_mux: bool = False) -> Tuple[bool, str]:
        with self._lock:
            session_dir = self._active_dir
            rec_id = self._active_id
            start_mono_ns = self._start_mono_ns
            self._active_dir = None
            self._active_id = ""
            self._start_mono = 0.0
            self._start_mono_ns = 0

        # 1. 移除共享内存标记，通知 ui_worker / guide_camera_feeder / libbtpcm.so 停止写盘
        try:
            if REC_ACTIVE_SHM.exists():
                REC_ACTIVE_SHM.unlink()
        except OSError:
            pass

        if session_dir is None:
            self.refresh_status(force=True)
            return False, "当前未在录屏"

        stop_mono_ns = time.monotonic_ns()
        # 2. 留出 0.45 秒让音频后台写盘线程（160ms 轮询）与渲染/摄像头进程把最后缓冲刷盘并关闭句柄
        time.sleep(0.45)

        meta_path = session_dir / "meta.json"
        meta = _read_json(meta_path)
        meta["stop_mono_ns"] = stop_mono_ns
        meta["duration_sec"] = round(max(0.0, (stop_mono_ns - start_mono_ns) / 1e9), 1)
        meta["status"] = "muxing"
        _write_json(meta_path, meta)

        # 3. 启动低优先级后台合成进程（退出应用时用 start_new_session 脱离主进程，保证秒回桌面）
        self._spawn_mux(session_dir, detach=detach_mux)
        self.store.update_recording(
            active=False,
            rec_id="",
            elapsed=0,
            muxing=True,
            message="录屏已停止，后台正在保存 MP4…",
        )
        return True, f"已停止录屏，正在后台合成 ({rec_id})"

    def _spawn_mux(self, session_dir: Path, detach: bool = False) -> None:
        try:
            log_fp = open(REC_MUX_LOG_PATH, "ab")
        except OSError:
            log_fp = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                [sys.executable, str(APP_DIR / "recorder.py"), "--mux", str(session_dir)],
                cwd=str(APP_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                start_new_session=detach,
            )
            if not detach:
                with self._lock:
                    self._mux_procs.append(proc)
        except OSError as exc:
            print(f"[recorder] spawn mux failed: {exc}", file=sys.stderr, flush=True)
        finally:
            if log_fp is not subprocess.DEVNULL:
                try:
                    log_fp.close()
                except OSError:
                    pass

    def refresh_status(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_refresh) < 1.0:
            return
        self._last_refresh = now

        with self._lock:
            active_dir = self._active_dir
            rec_id = self._active_id
            start_mono = self._start_mono
            alive = [p for p in self._mux_procs if p.poll() is None]
            self._mux_procs = alive
            muxing_local = len(alive) > 0

        free_gb = get_disk_free_gb(RECORDINGS_DIR)

        # 若空间过低自动停止录屏保护系统
        if active_dir is not None and free_gb < MIN_FREE_GB:
            self.stop_recording(detach_mux=False)
            return

        recs = self.list_recordings()
        muxing = muxing_local or any(r.get("status") == "muxing" for r in recs)
        ready_count = sum(1 for r in recs if r.get("status") == "ready")

        if active_dir is not None:
            elapsed = max(0, int(now - start_mono))
            msg = f"正在录屏 {_fmt_duration(elapsed)} · 剩余 {free_gb:.1f} GB"
        elif muxing:
            elapsed = 0
            msg = f"后台正在合成 MP4… · 剩余 {free_gb:.1f} GB"
        else:
            elapsed = 0
            msg = f"本机剩余 {free_gb:.1f} GB · 已保存 {ready_count} 条录像"

        self.store.update_recording(
            active=active_dir is not None,
            rec_id=rec_id,
            elapsed=elapsed,
            muxing=muxing,
            count=ready_count,
            disk_free_gb=free_gb,
            message=msg,
        )

    def list_recordings(self) -> List[Dict]:
        items: List[Dict] = []
        if not RECORDINGS_DIR.is_dir():
            return items
        try:
            dirs = sorted(
                (p for p in RECORDINGS_DIR.iterdir() if p.is_dir() and _valid_rec_id(p.name)),
                key=lambda p: p.name,
                reverse=True,
            )
        except OSError:
            return items

        with self._lock:
            cur_id = self._active_id
            cur_elapsed = max(0.0, time.monotonic() - self._start_mono) if cur_id else 0.0

        for d in dirs[:50]:
            meta = _read_json(d / "meta.json")
            status = str(meta.get("status") or ("recording" if d.name == cur_id else "unknown"))
            if d.name == cur_id:
                status = "recording"
                dur = round(cur_elapsed, 1)
            else:
                dur = float(meta.get("duration_sec") or 0.0)
            files = []
            for fname, label in (
                ("screen_with_audio.mp4", "屏幕录像 (640×480+双轨声音)"),
                ("camera_with_audio.mp4", "摄像头大画面 (512×384+双轨声音)"),
                ("audio_mix.wav", "纯净双轨混音 (WAV)"),
            ):
                fp = d / fname
                if fp.is_file() and fp.stat().st_size > 0:
                    files.append({
                        "name": fname,
                        "label": label,
                        "size_mb": round(fp.stat().st_size / (1024 * 1024), 2),
                    })
            items.append({
                "id": d.name,
                "created_at": str(meta.get("created_at") or d.name),
                "status": status,
                "duration_sec": dur,
                "duration_text": _fmt_duration(dur),
                "size_mb": round(_dir_size_bytes(d) / (1024 * 1024), 2),
                "has_raw": (d / "raw").is_dir(),
                "error": str(meta.get("error") or ""),
                "files": files,
            })
        return items

    def remux_recording(self, rec_id: str) -> Tuple[bool, str]:
        if not _valid_rec_id(rec_id):
            return False, "无效的录像 ID"
        with self._lock:
            if rec_id == self._active_id:
                return False, "该录像正在录制中"
        session_dir = RECORDINGS_DIR / rec_id
        if not (session_dir / "raw").is_dir():
            return False, "原始轨道已清理，无需重复合成"
        self._spawn_mux(session_dir, detach=False)
        self.refresh_status(force=True)
        return True, f"已开始重新合成 {rec_id}"

    def delete_recording(self, rec_id: str) -> Tuple[bool, str]:
        if not _valid_rec_id(rec_id):
            return False, "无效的录像 ID"
        with self._lock:
            if rec_id == self._active_id:
                return False, "不能删除正在录制的会话"
        target = RECORDINGS_DIR / rec_id
        if not target.is_dir():
            return False, "录像不存在"
        try:
            shutil.rmtree(target)
        except OSError as exc:
            return False, f"删除失败: {exc}"
        self.refresh_status(force=True)
        return True, "已删除"

    def resolve_download_path(self, rec_id: str, filename: str) -> Optional[Path]:
        if not _valid_rec_id(rec_id):
            return None
        if filename not in ("screen_with_audio.mp4", "camera_with_audio.mp4", "audio_mix.wav"):
            return None
        fp = (RECORDINGS_DIR / rec_id / filename).resolve()
        try:
            fp.relative_to(RECORDINGS_DIR.resolve())
        except ValueError:
            return None
        return fp if fp.is_file() else None


def main() -> int:
    parser = argparse.ArgumentParser(description="松果汪板端录屏离线合成工具")
    parser.add_argument("--mux", type=str, help="合成指定录像目录")
    parser.add_argument("--keep-raw", action="store_true", help="合成后保留 raw/ 目录用于调试")
    args = parser.parse_args()
    if args.mux:
        ok = mux_session(Path(args.mux), keep_raw=args.keep_raw)
        return 0 if ok else 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
