"""松果汪导盲小助手 (PineaGuide) 配置文件。

不包含任何 API Key。模型认证默认复用板子在 MAP 平台扫码绑定的设备凭证；
如需配置家属紧急通知 Webhook（飞书 / 钉钉 / Bark / 企业微信），
可通过环境变量 PINEA_SOS_WEBHOOK 或在本机 Web 控制台修改 user_settings.json。
"""
import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ASSETS_DIR = APP_DIR / "assets"
USER_SETTINGS_PATH = APP_DIR / "user_settings.json"
TRIP_LOG_PATH = APP_DIR / "trip_logs.jsonl"
O5_CONFIG_PATH = APP_DIR / "o5_guide_config.json"
O5_LOG_PATH = APP_DIR / "o5_guide.log"

# 板端本地录屏存储目录（位于系统主分区 58GB 存储空间）与进程间录制标记
RECORDINGS_DIR = Path("/root/pinea_recordings")
REC_ACTIVE_SHM = Path("/dev/shm/pinea_guide_rec_active")
REC_MUX_LOG_PATH = APP_DIR / "recorder_mux.log"

# O5 Harness 官方目录（只读引用，不修改 /maixapp/modelbest/ 下的任何文件）
O5_DIR = Path("/maixapp/modelbest/current/apps/map_omni_cam2")
O5_BIN = O5_DIR / "o5-harness-rs"
BUSY_FILE = Path("/maixapp/modelbest/run/busy")

# 摄像头画中画共享内存路径（RAM tmpfs，零磁盘磨损）
PIP_SHM_PATH = Path("/dev/shm/pinea_guide_pip.rgb")
PIP_WIDTH = 152
PIP_HEIGHT = 114

# 本地工具与状态服务端口
TOOL_SERVER_HOST = "0.0.0.0"
TOOL_SERVER_PORT = 8765
TOOL_BASE_URL = f"http://127.0.0.1:{TOOL_SERVER_PORT}"

# 屏幕分辨率
SCREEN_W = 640
SCREEN_H = 480

# 触摸按钮热区（x0, y0, x1, y1）
BTN_EXIT = (562, 10, 628, 54)
BTN_MODE = (16, 414, 208, 468)
BTN_PIP = (220, 414, 412, 468)
BTN_SOS = (424, 414, 624, 468)
BTN_PIP_BOX = (16, 194, 182, 322)
BTN_SOS_DISMISS = (16, 396, 624, 470)
BTN_SETTINGS = (496, 12, 554, 52)
BTN_VOL_DOWN = (24, 306, 308, 400)
BTN_VOL_UP = (332, 306, 616, 400)
BTN_SETTINGS_BACK = (24, 414, 616, 468)
BTN_SETTINGS_SOUND = (20, 12, 206, 60)
BTN_SETTINGS_BLUETOOTH = (220, 12, 420, 60)
BTN_SETTINGS_RECORD = (434, 12, 620, 60)
BTN_REC_AUTO_TOGGLE = (24, 166, 616, 260)
BTN_REC_MANUAL_TOGGLE = (24, 282, 616, 376)
BTN_BT_SCAN = (24, 352, 304, 406)
BTN_BT_DISCONNECT = (316, 352, 616, 406)
BTN_BT_DEVICE_ROWS = (
    (24, 152, 616, 196),
    (24, 200, 616, 244),
    (24, 248, 616, 292),
    (24, 296, 616, 340),
)

# 音量设置范围与步进（0 = 静音）
VOLUME_MIN = 0
VOLUME_MAX = 100
VOLUME_STEP = 10

# 主进程 <-> 独立 UI 渲染子进程的 /dev/shm 原子文件交换路径
RENDER_STATE_PATH = Path("/dev/shm/pinea_guide_state.json")
RENDER_FRAME_PATH = Path("/dev/shm/pinea_guide_frame.rgb")
RENDER_LOG_PATH = APP_DIR / "ui_worker.log"
# 渲染节拍：
# - 实景画中画开启且有新帧时用约 7 FPS，给 O5 音频线程留出余量
# - 常规状态变化时用 ~10 FPS
# - 关闭实景或处于设置页静止时降到 ~2.2 FPS 省电
PIP_RENDER_INTERVAL = 0.14
RENDER_INTERVAL = 0.10
IDLE_RENDER_INTERVAL = 0.45

# 默认用户设置（会被 user_settings.json 覆盖）
DEFAULT_SETTINGS = {
    "contact_name": "家人（演示）",
    "contact_phone": "138-0000-8888",
    "wearer_note": "视障人士独自出行，如需帮助请致电上方联系人",
    "voice": "builtin:ref_minicpm_signature_fix.wav",
    "output_volume": 30,
    "show_pip": True,
    "auto_record": False,
    "record_camera": True,
    "sos_webhook_url": "",  # 可填飞书/钉钉/企业微信机器人 Webhook，留空则仅板端展示+记录
}


def load_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    if USER_SETTINGS_PATH.is_file():
        try:
            data = json.loads(USER_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        except (OSError, ValueError):
            pass
    env_hook = os.environ.get("PINEA_SOS_WEBHOOK", "").strip()
    if env_hook:
        cfg["sos_webhook_url"] = env_hook
    try:
        cfg["output_volume"] = max(VOLUME_MIN, min(VOLUME_MAX, int(cfg.get("output_volume", 30))))
    except (TypeError, ValueError):
        cfg["output_volume"] = 30
    return cfg


def save_settings(updates: dict) -> dict:
    cfg = load_settings()
    for k, v in updates.items():
        if k in DEFAULT_SETTINGS:
            cfg[k] = v
    tmp = USER_SETTINGS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, USER_SETTINGS_PATH)
    return cfg
