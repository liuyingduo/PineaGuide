"""线程安全的全局导航状态与可复现出行日志管理。"""
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Deque, Dict, List, Optional

from config import TRIP_LOG_PATH, VOLUME_MAX, VOLUME_MIN, load_settings, save_settings


MODE_LABELS = {
    "cruise": "巡航导盲",
    "crossing": "过马路模式",
    "indoor": "室内走廊",
}

CATEGORY_LABELS = {
    "clear": "前方畅通",
    "obstacle": "前方障碍",
    "stairs": "台阶落差",
    "vehicle": "注意来车",
    "traffic_light": "红绿灯",
    "branch": "低矮树枝",
    "construction": "施工围挡",
    "other": "环境提醒",
}


@dataclass
class GuideState:
    # 连接状态: waking | connecting | ready | error
    connection: str = "waking"
    connection_detail: str = "正在唤醒小松果..."

    # 安全与导航状态: safe | caution | danger
    level: str = "safe"
    category: str = "clear"
    direction: str = "straight"  # straight | left | right | stop
    short_tip: str = "小松果正在准备出发，请稍候~"

    # 红绿灯状态: none | red | yellow | green
    traffic_light: str = "none"
    traffic_can_cross: bool = False
    traffic_updated_at: float = 0.0

    # 导航模式: cruise | crossing | indoor
    nav_mode: str = "cruise"

    # 语音互动状态（由 Harness 日志同步）
    is_speaking: bool = False
    is_listening: bool = False
    last_audio_ts: float = 0.0

    # SOS 紧急联系卡
    sos_active: bool = False
    sos_reason: str = ""
    sos_notified: str = ""  # "", "已推送家属提醒", "板端已记录"

    # 画中画摄像头预览开关
    show_pip: bool = True

    # 屏幕设置页与音量（0 = 静音，100 = 最大）
    settings_open: bool = False
    settings_tab: str = "sound"  # sound | bluetooth | record
    output_volume: int = 30

    # 板端录屏状态（支持屏幕 + 独立摄像头大画面 + 双轨声音）
    auto_record: bool = False
    rec_active: bool = False
    rec_id: str = ""
    rec_elapsed: int = 0
    rec_muxing: bool = False
    rec_count: int = 0
    disk_free_gb: float = 0.0
    rec_message: str = "本机存储录屏准备就绪"

    # 蓝牙耳机设置（后台 BluetoothManager 更新）
    bt_ready: bool = False
    bt_busy: str = ""  # "" | scanning | connecting | disconnecting
    bt_message: str = "正在检查蓝牙适配器…"
    bt_devices: List[Dict] = field(default_factory=list)
    bt_connected_mac: str = ""
    bt_audio_mac: str = ""
    bt_target_mac: str = ""

    # 时间戳与统计
    state_updated_at: float = field(default_factory=time.monotonic)
    hazard_count: int = 0
    tool_call_count: int = 0
    session_id: str = ""


class StateStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        settings = load_settings()
        self._state = GuideState(
            show_pip=bool(settings.get("show_pip", True)),
            output_volume=int(settings.get("output_volume", 30)),
            auto_record=bool(settings.get("auto_record", False)),
        )
        self._recent_events: Deque[Dict] = deque(maxlen=50)
        self._load_recent_logs()

    def _load_recent_logs(self) -> None:
        if not TRIP_LOG_PATH.is_file():
            return
        try:
            lines = TRIP_LOG_PATH.read_text(encoding="utf-8").splitlines()[-30:]
            for ln in lines:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    self._recent_events.append(json.loads(ln))
                except ValueError:
                    pass
        except OSError:
            pass

    def _append_log(self, event_type: str, payload: Dict) -> Dict:
        record = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": event_type,
            **payload,
        }
        self._recent_events.append(record)
        try:
            with TRIP_LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return record

    def snapshot(self) -> Dict:
        now = time.monotonic()
        with self._lock:
            s = self._state
            # 红绿灯显示 18 秒后自动收起（除非在过马路模式且仍在危险/等待）
            traffic = s.traffic_light
            if traffic != "none" and (now - s.traffic_updated_at) > 20.0:
                traffic = "none"
            # 危险/注意提示 14 秒无新预警后平滑回到安全巡航状态
            level = s.level
            direction = s.direction
            category = s.category
            tip = s.short_tip
            if level in ("caution", "danger") and (now - s.state_updated_at) > 14.0:
                if traffic != "red":
                    level = "safe"
                    direction = "straight"
                    category = "clear"
                    tip = "前方路况已恢复平稳，随时可以问我哦"
            is_speaking = s.is_speaking and (now - s.last_audio_ts) < 8.0
            return {
                "connection": s.connection,
                "connection_detail": s.connection_detail,
                "level": level,
                "category": category,
                "category_label": CATEGORY_LABELS.get(category, "环境提醒"),
                "direction": direction,
                "short_tip": tip,
                "traffic_light": traffic,
                "traffic_can_cross": s.traffic_can_cross,
                "nav_mode": s.nav_mode,
                "nav_mode_label": MODE_LABELS.get(s.nav_mode, "巡航导盲"),
                "is_speaking": is_speaking,
                "is_listening": s.is_listening,
                "sos_active": s.sos_active,
                "sos_reason": s.sos_reason,
                "sos_notified": s.sos_notified,
                "show_pip": s.show_pip,
                "settings_open": s.settings_open,
                "settings_tab": s.settings_tab,
                "output_volume": s.output_volume,
                "auto_record": s.auto_record,
                "rec_active": s.rec_active,
                "rec_id": s.rec_id,
                "rec_elapsed": s.rec_elapsed,
                "rec_muxing": s.rec_muxing,
                "rec_count": s.rec_count,
                "disk_free_gb": s.disk_free_gb,
                "rec_message": s.rec_message,
                "bt_ready": s.bt_ready,
                "bt_busy": s.bt_busy,
                "bt_message": s.bt_message,
                "bt_devices": [dict(d) for d in s.bt_devices],
                "bt_connected_mac": s.bt_connected_mac,
                "bt_audio_mac": s.bt_audio_mac,
                "bt_target_mac": s.bt_target_mac,
                "hazard_count": s.hazard_count,
                "tool_call_count": s.tool_call_count,
                "session_id": s.session_id,
                "state_age": now - s.state_updated_at,
            }

    def recent_events(self, limit: int = 20) -> List[Dict]:
        with self._lock:
            return list(self._recent_events)[-limit:]

    def set_connection(self, status: str, detail: str, session_id: str = "") -> None:
        with self._lock:
            self._state.connection = status
            self._state.connection_detail = detail
            if session_id:
                self._state.session_id = session_id
            if status == "ready" and self._state.tool_call_count == 0:
                self._state.level = "safe"
                self._state.short_tip = "小松果已就位！往前走或直接问我吧"
                self._state.state_updated_at = time.monotonic()

    def set_speaking(self, speaking: bool) -> None:
        with self._lock:
            self._state.is_speaking = speaking
            self._state.last_audio_ts = time.monotonic()
            if speaking:
                self._state.is_listening = False

    def set_listening(self, listening: bool) -> None:
        with self._lock:
            self._state.is_listening = listening
            if listening:
                self._state.is_speaking = False

    def update_guide_state(
        self,
        level: str,
        category: str,
        direction: str,
        short_tip: str,
        source: str = "model",
    ) -> Dict:
        level = level if level in ("safe", "caution", "danger") else "caution"
        category = category if category in CATEGORY_LABELS else "other"
        direction = direction if direction in ("straight", "left", "right", "stop") else "straight"
        short_tip = (short_tip or CATEGORY_LABELS[category]).strip()[:36]

        with self._lock:
            self._state.level = level
            self._state.category = category
            self._state.direction = direction
            self._state.short_tip = short_tip
            self._state.state_updated_at = time.monotonic()
            self._state.sos_active = False
            if source == "model":
                self._state.tool_call_count += 1
            if level in ("caution", "danger"):
                self._state.hazard_count += 1
            rec = self._append_log(
                "guide_state",
                {
                    "source": source,
                    "level": level,
                    "category": category,
                    "direction": direction,
                    "tip": short_tip,
                },
            )
        return rec

    def set_traffic_light(
        self,
        color: str,
        can_cross: bool,
        tip: str = "",
        source: str = "model",
    ) -> Dict:
        color = color if color in ("red", "yellow", "green", "none") else "none"
        now = time.monotonic()
        with self._lock:
            self._state.traffic_light = color
            self._state.traffic_can_cross = bool(can_cross)
            self._state.traffic_updated_at = now
            self._state.state_updated_at = now
            self._state.category = "traffic_light"
            self._state.sos_active = False
            if source == "model":
                self._state.tool_call_count += 1
            if color == "red":
                self._state.level = "danger"
                self._state.direction = "stop"
                self._state.short_tip = (tip or "红灯亮起，请原地停步等待").strip()[:36]
                self._state.hazard_count += 1
            elif color == "yellow":
                self._state.level = "caution"
                self._state.direction = "stop"
                self._state.short_tip = (tip or "黄灯闪烁，请暂停等待").strip()[:36]
            elif color == "green":
                self._state.level = "safe" if can_cross else "caution"
                self._state.direction = "straight" if can_cross else "stop"
                self._state.short_tip = (tip or "绿灯亮了，注意来车安全通行").strip()[:36]
            else:
                self._state.short_tip = (tip or "已离开路口，继续安全前行").strip()[:36]
            rec = self._append_log(
                "traffic_light",
                {
                    "source": source,
                    "color": color,
                    "can_cross": bool(can_cross),
                    "tip": self._state.short_tip,
                },
            )
        return rec

    def switch_mode(self, mode: Optional[str] = None, source: str = "touch") -> str:
        order = ("cruise", "crossing", "indoor")
        with self._lock:
            if mode not in MODE_LABELS:
                idx = order.index(self._state.nav_mode) if self._state.nav_mode in order else 0
                mode = order[(idx + 1) % len(order)]
            self._state.nav_mode = mode
            self._state.short_tip = f"已切换到【{MODE_LABELS[mode]}】"
            self._state.state_updated_at = time.monotonic()
            if source == "model":
                self._state.tool_call_count += 1
            self._append_log("mode_switch", {"source": source, "mode": mode})
            return mode

    def trigger_sos(self, reason: str, notified_msg: str = "", source: str = "model") -> Dict:
        reason = (reason or "用户触发紧急联系卡").strip()[:40]
        with self._lock:
            self._state.sos_active = True
            self._state.sos_reason = reason
            self._state.sos_notified = notified_msg
            self._state.settings_open = False
            self._state.state_updated_at = time.monotonic()
            if source == "model":
                self._state.tool_call_count += 1
            rec = self._append_log(
                "sos",
                {"source": source, "reason": reason, "notified": notified_msg},
            )
        return rec

    def dismiss_sos(self) -> None:
        with self._lock:
            self._state.sos_active = False
            self._state.short_tip = "已返回导盲画面，继续为你保驾护航"
            self._state.state_updated_at = time.monotonic()

    def toggle_pip(self) -> bool:
        with self._lock:
            self._state.show_pip = not self._state.show_pip
            return self._state.show_pip

    def set_settings_open(self, opened: bool) -> bool:
        with self._lock:
            self._state.settings_open = bool(opened)
            return self._state.settings_open

    def set_settings_tab(self, tab: str) -> str:
        if tab not in ("sound", "bluetooth", "record"):
            tab = "sound"
        with self._lock:
            self._state.settings_tab = tab
        return tab

    def set_auto_record(self, enabled: bool, source: str = "touch") -> bool:
        target = bool(enabled)
        with self._lock:
            changed = self._state.auto_record != target
            self._state.auto_record = target
            if changed:
                self._append_log("auto_record", {"source": source, "enabled": target})
        if changed:
            try:
                save_settings({"auto_record": target})
            except OSError:
                pass
        return target

    def update_recording(self, **changes) -> None:
        allowed = {
            "active": "rec_active",
            "rec_id": "rec_id",
            "elapsed": "rec_elapsed",
            "muxing": "rec_muxing",
            "count": "rec_count",
            "disk_free_gb": "disk_free_gb",
            "message": "rec_message",
        }
        with self._lock:
            for key, val in changes.items():
                attr = allowed.get(key)
                if attr is not None:
                    setattr(self._state, attr, val)

    def update_bluetooth(self, **changes) -> None:
        """后台蓝牙线程更新展示状态；只接受白名单字段。"""
        allowed = {
            "ready": "bt_ready",
            "busy": "bt_busy",
            "message": "bt_message",
            "devices": "bt_devices",
            "connected_mac": "bt_connected_mac",
            "audio_mac": "bt_audio_mac",
            "target_mac": "bt_target_mac",
        }
        with self._lock:
            for key, val in changes.items():
                attr = allowed.get(key)
                if attr is None:
                    continue
                if key == "devices":
                    val = [dict(d) for d in val]
                setattr(self._state, attr, val)

    def adjust_volume(self, delta: int, source: str = "touch") -> int:
        with self._lock:
            current = self._state.output_volume
        return self.set_volume(current + int(delta), source=source)

    def set_volume(self, value, source: str = "touch") -> int:
        """更新音量（0~100），立即反映到状态供设置页显示，并持久化到 user_settings.json。"""
        with self._lock:
            current = self._state.output_volume
        try:
            target = int(round(float(value)))
        except (TypeError, ValueError):
            return current
        target = max(VOLUME_MIN, min(VOLUME_MAX, target))
        changed = target != current
        with self._lock:
            self._state.output_volume = target
            if changed:
                self._append_log(
                    "volume",
                    {"source": source, "output_volume": target},
                )
        if changed:
            try:
                save_settings({"output_volume": target})
            except OSError:
                pass
        return target
