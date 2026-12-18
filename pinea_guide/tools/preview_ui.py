"""本地渲染 4 个核心界面的 640x480 预览图，检查文字排版、卡通配色与对齐。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui_renderer import CartoonRenderer  # noqa: E402

OUT = Path(r"C:\Users\27119\.gemini\antigravity\brain\81706959-991b-4dac-9dfe-9b7bf1dffbaf\scratch\ui_preview")
OUT.mkdir(parents=True, exist_ok=True)

r = CartoonRenderer()

samples = {
    "01_safe": {
        "connection": "ready", "connection_detail": "实时导盲在线",
        "level": "safe", "category": "clear", "category_label": "前方畅通",
        "direction": "straight", "short_tip": "前方人行道畅通，请放心直行哦",
        "traffic_light": "none", "traffic_can_cross": False,
        "nav_mode": "cruise", "nav_mode_label": "巡航导盲",
        "is_speaking": False, "is_listening": False,
        "sos_active": False, "sos_reason": "", "sos_notified": "",
        "show_pip": True, "hazard_count": 3, "tool_call_count": 6,
    },
    "02_caution_stairs": {
        "connection": "ready", "connection_detail": "实时导盲在线",
        "level": "caution", "category": "stairs", "category_label": "台阶落差",
        "direction": "left", "short_tip": "前方2米有下台阶，请靠左慢行",
        "traffic_light": "none", "traffic_can_cross": False,
        "nav_mode": "cruise", "nav_mode_label": "巡航导盲",
        "is_speaking": True, "is_listening": False,
        "sos_active": False, "sos_reason": "", "sos_notified": "",
        "show_pip": True, "hazard_count": 4, "tool_call_count": 8,
    },
    "03_danger_redlight": {
        "connection": "ready", "connection_detail": "实时导盲在线",
        "level": "danger", "category": "traffic_light", "category_label": "红绿灯",
        "direction": "stop", "short_tip": "红灯亮起！请原地停步等待",
        "traffic_light": "red", "traffic_can_cross": False,
        "nav_mode": "crossing", "nav_mode_label": "过马路模式",
        "is_speaking": True, "is_listening": False,
        "sos_active": False, "sos_reason": "", "sos_notified": "",
        "show_pip": True, "hazard_count": 5, "tool_call_count": 10,
    },
    "04_sos_card": {
        "connection": "ready", "connection_detail": "实时导盲在线",
        "level": "safe", "category": "clear", "category_label": "前方畅通",
        "direction": "stop", "short_tip": "",
        "traffic_light": "none", "traffic_can_cross": False,
        "nav_mode": "cruise", "nav_mode_label": "巡航导盲",
        "is_speaking": False, "is_listening": False,
        "sos_active": True, "sos_reason": "用户语音请求协助", "sos_notified": "已向家属推送紧急提醒",
        "show_pip": True, "hazard_count": 5, "tool_call_count": 11,
    },
}

for name, snap in samples.items():
    im = r.render(snap)
    p = OUT / f"{name}.png"
    im.save(p)
    print("Wrote", p)
