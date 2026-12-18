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

# 默认用户设置（会被 user_settings.json 覆盖）
DEFAULT_SETTINGS = {
    "contact_name": "家人（演示）",
    "contact_phone": "138-0000-8888",
    "wearer_note": "视障人士独自出行，如需帮助请致电上方联系人",
    "voice": "builtin:zh-female-calm.wav",
    "output_volume": 55,
    "show_pip": True,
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
