"""松果汪导盲小助手 — 640x480 超萌卡通界面渲染引擎（基于 Pillow）。

所有图标（爪印、方向箭头、红绿灯、声波、星光、小相机、爱心、盾牌）均用原生矢量绘制，
不依赖系统 Emoji 字体，确保在板端思源黑体下零乱码、零方块、高帧率抗锯齿。
"""
import math
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from config import (
    ASSETS_DIR,
    BTN_EXIT,
    BTN_MODE,
    BTN_PIP,
    BTN_PIP_BOX,
    BTN_SOS,
    BTN_SOS_DISMISS,
    BTN_SETTINGS,
    BTN_SETTINGS_BACK,
    BTN_SETTINGS_BLUETOOTH,
    BTN_SETTINGS_RECORD,
    BTN_SETTINGS_SOUND,
    BTN_REC_AUTO_TOGGLE,
    BTN_REC_MANUAL_TOGGLE,
    BTN_BT_SCAN,
    BTN_BT_DISCONNECT,
    BTN_BT_DEVICE_ROWS,
    BTN_VOL_DOWN,
    BTN_VOL_UP,
    PIP_HEIGHT,
    PIP_SHM_PATH,
    PIP_WIDTH,
    SCREEN_H,
    SCREEN_W,
    load_settings,
)

# 卡通主题配色（暖棕粗描边 + 软萌马卡龙高对比）
OUTLINE = (74, 50, 34)       # #4A3222 巧克力暖棕描边
TEXT_DARK = (62, 40, 26)
TEXT_MUTED = (128, 98, 76)
WHITE = (255, 255, 255)
CREAM = (255, 252, 244)

THEMES = {
    "safe": {
        "bg": (223, 250, 232),
        "dot": (196, 241, 212),
        "hill": (190, 238, 208),
        "accent": (46, 179, 102),
        "pill_bg": (201, 247, 218),
        "shadow": (175, 224, 193),
    },
    "caution": {
        "bg": (255, 245, 202),
        "dot": (255, 232, 154),
        "hill": (255, 228, 145),
        "accent": (235, 148, 20),
        "pill_bg": (255, 233, 140),
        "shadow": (235, 206, 128),
    },
    "danger": {
        "bg": (255, 220, 214),
        "dot": (255, 195, 188),
        "hill": (255, 188, 180),
        "accent": (232, 62, 54),
        "pill_bg": (255, 178, 170),
        "shadow": (235, 168, 160),
    },
    "waking": {
        "bg": (238, 233, 255),
        "dot": (221, 212, 252),
        "hill": (216, 207, 250),
        "accent": (126, 98, 214),
        "pill_bg": (222, 214, 252),
        "shadow": (196, 186, 232),
    },
}

def _find_font_path() -> Optional[str]:
    candidates = [
        "/maixapp/share/font/SourceHanSansCN-Regular.otf",
        "/maixapp/apps/scan_qrcode/assets/GenShinGothic-Monospace-Medium-2.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def _draw_cartoon_box(
    d: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    radius: int,
    fill: Tuple[int, int, int],
    shadow: Optional[Tuple[int, int, int]] = None,
    outline: Tuple[int, int, int] = OUTLINE,
    width: int = 3,
    shadow_offset: int = 4,
) -> None:
    x0, y0, x1, y1 = box
    if shadow is not None:
        d.rounded_rectangle(
            (x0 + shadow_offset, y0 + shadow_offset, x1 + shadow_offset, y1 + shadow_offset),
            radius=radius,
            fill=shadow,
        )
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _draw_paw(d: ImageDraw.ImageDraw, cx: int, cy: int, s: float = 1.0, color=OUTLINE) -> None:
    # 掌心
    d.ellipse((cx - 7 * s, cy - 3 * s, cx + 7 * s, cy + 8 * s), fill=color)
    # 三个小肉垫脚趾
    for ox, oy in ((-7, -6), (0, -9), (7, -6)):
        d.ellipse((cx + (ox - 3) * s, cy + (oy - 3) * s, cx + (ox + 3) * s, cy + (oy + 3) * s), fill=color)


def _draw_sparkle(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int, color=(255, 224, 92)) -> None:
    pts = [
        (cx, cy - r),
        (cx + r // 3, cy - r // 3),
        (cx + r, cy),
        (cx + r // 3, cy + r // 3),
        (cx, cy + r),
        (cx - r // 3, cy + r // 3),
        (cx - r, cy),
        (cx - r // 3, cy - r // 3),
    ]
    d.polygon(pts, fill=color, outline=OUTLINE)


def _draw_heart(d: ImageDraw.ImageDraw, cx: int, cy: int, s: float = 1.0, fill=(255, 102, 102)) -> None:
    r = int(8 * s)
    d.ellipse((cx - r * 2 + 2, cy - r, cx + 2, cy + r), fill=fill)
    d.ellipse((cx - 2, cy - r, cx + r * 2 - 2, cy + r), fill=fill)
    d.polygon([(cx - r * 2 + 3, cy + 1), (cx + r * 2 - 3, cy + 1), (cx, cy + int(r * 2.1))], fill=fill)


def _draw_direction_arrow(
    d: ImageDraw.ImageDraw, cx: int, cy: int, direction: str, color: Tuple[int, int, int]
) -> None:
    if direction == "left":
        pts = [
            (cx - 32, cy),
            (cx - 4, cy - 22),
            (cx - 4, cy - 10),
            (cx + 30, cy - 10),
            (cx + 30, cy + 10),
            (cx - 4, cy + 10),
            (cx - 4, cy + 22),
        ]
        d.polygon(pts, fill=color, outline=OUTLINE)
    elif direction == "right":
        pts = [
            (cx + 32, cy),
            (cx + 4, cy - 22),
            (cx + 4, cy - 10),
            (cx - 30, cy - 10),
            (cx - 30, cy + 10),
            (cx + 4, cy + 10),
            (cx + 4, cy + 22),
        ]
        d.polygon(pts, fill=color, outline=OUTLINE)
    elif direction == "stop":
        # 八角红牌 + 白色大叹号
        r = 25
        k = 10
        pts = [
            (cx - k, cy - r), (cx + k, cy - r),
            (cx + r, cy - k), (cx + r, cy + k),
            (cx + k, cy + r), (cx - k, cy + r),
            (cx - r, cy + k), (cx - r, cy - k),
        ]
        d.polygon(pts, fill=(235, 64, 56), outline=OUTLINE)
        d.rounded_rectangle((cx - 4, cy - 14, cx + 4, cy + 3), radius=3, fill=WHITE)
        d.ellipse((cx - 4, cy + 7, cx + 4, cy + 15), fill=WHITE)
    else:  # straight
        pts = [
            (cx, cy - 26),
            (cx + 22, cy - 2),
            (cx + 10, cy - 2),
            (cx + 10, cy + 24),
            (cx - 10, cy + 24),
            (cx - 10, cy - 2),
            (cx - 22, cy - 2),
        ]
        d.polygon(pts, fill=color, outline=OUTLINE)


def _wrap_cn(text: str, max_chars: int) -> List[str]:
    text = text.strip()
    if len(text) <= max_chars:
        return [text]
    lines: List[str] = []
    cur = ""
    for ch in text:
        cur += ch
        if len(cur) >= max_chars:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return lines[:3]


class CartoonRenderer:
    def __init__(self) -> None:
        font_path = _find_font_path()
        self.font_16 = self._load_font(font_path, 16)
        self.font_18 = self._load_font(font_path, 18)
        self.font_20 = self._load_font(font_path, 20)
        self.font_24 = self._load_font(font_path, 24)
        self.font_26 = self._load_font(font_path, 26)
        self.font_30 = self._load_font(font_path, 30)
        self.font_34 = self._load_font(font_path, 34)
        self.font_48 = self._load_font(font_path, 48)

        self.sprites: Dict[str, Image.Image] = {}
        for name in ("pup_happy", "pup_blink", "pup_listen", "pup_caution", "pup_danger", "pup_sos", "pup_sleepy"):
            p = ASSETS_DIR / f"{name}.png"
            if p.is_file():
                self.sprites[name] = Image.open(p).convert("RGBA")

        # 预渲染各主题静态背景（极速贴图，省 CPU）
        self.bg_cache: Dict[str, Image.Image] = {k: self._make_bg(k) for k in THEMES}
        self.sos_bg = self._make_sos_bg()
        self.settings_bg = self._make_settings_bg()

        # 预生成画中画圆角遮罩
        self.pip_mask = Image.new("L", (PIP_WIDTH, PIP_HEIGHT), 0)
        ImageDraw.Draw(self.pip_mask).rounded_rectangle((0, 0, PIP_WIDTH - 1, PIP_HEIGHT - 1), radius=14, fill=255)
        self._last_pip_img: Optional[Image.Image] = None
        self._last_pip_mtime: float = 0.0

        # 缓存用户联系信息（每 2 秒刷新一次）
        self._settings = load_settings()
        self._settings_ts = time.monotonic()

        # 文本位图缓存：每个不同的 (文字, 字体, 颜色, 锚点, 描边) 只光栅化一次，
        # 后续帧只做 alpha 贴图，避免长期高频调用 Pillow/FreeType 的原生文字渲染路径。
        self._text_sprite_cache: Dict[tuple, tuple] = {}
        # 静态装饰层缓存：(主题, 是否显示实景窗, 是否红绿灯模式) -> 已画好底框的整幅图
        self._static_cache: Dict[tuple, Image.Image] = {}

    @staticmethod
    def _load_font(path: Optional[str], size: int) -> ImageFont.FreeTypeFont:
        if path:
            try:
                # 稳定性加固：导盲界面只包含中文/英文短句，不需要复杂脚本的双向排版。
                # 板端 Pillow 12 默认的 RAQM/HarfBuzz 排字路径绵长且曾出现在 GDB 崩溃栈中，
                # 这里改走 FreeType 自带的 BASIC 排版；Pillow 绘制也已经隔离到
                # ui_worker.py 单线程子进程，并配合文本精灵缓存，缩小原生调用面和频率。
                return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)
            except OSError:
                pass
        return ImageFont.load_default()

    def _make_bg(self, theme_key: str) -> Image.Image:
        th = THEMES[theme_key]
        img = Image.new("RGB", (SCREEN_W, SCREEN_H), th["bg"])
        d = ImageDraw.Draw(img)
        # 柔和波点装饰
        dots = [
            (46, 90, 20), (140, 130, 12), (590, 96, 22), (510, 150, 14),
            (84, 360, 16), (566, 340, 18), (220, 94, 10), (446, 102, 12),
        ]
        for x, y, r in dots:
            d.ellipse((x - r, y - r, x + r, y + r), fill=th["dot"])
        # 底部圆弧草坡/小山丘
        d.ellipse((-80, 298, SCREEN_W + 80, 560), fill=th["hill"])
        # 小狗背后的柔和光环
        d.ellipse((194, 68, 446, 320), fill=WHITE)
        return img

    def _make_sos_bg(self) -> Image.Image:
        img = Image.new("RGB", (SCREEN_W, SCREEN_H), (255, 246, 238))
        d = ImageDraw.Draw(img)
        # 顶部醒目紧急横幅
        d.rectangle((0, 0, SCREEN_W, 66), fill=(232, 62, 54))
        d.line((0, 66, SCREEN_W, 66), fill=OUTLINE, width=4)
        # 柔和爱心圆底
        d.ellipse((16, 86, 244, 314), fill=(255, 226, 222), outline=(255, 182, 176), width=4)
        return img

    def _make_settings_bg(self) -> Image.Image:
        """声音设置页的柔和天空蓝卡通底图。"""
        img = Image.new("RGB", (SCREEN_W, SCREEN_H), (232, 245, 253))
        d = ImageDraw.Draw(img)
        for x, y, r in ((48, 112, 22), (226, 82, 14), (602, 112, 24), (476, 300, 12), (88, 390, 18), (590, 396, 20)):
            d.ellipse((x - r, y - r, x + r, y + r), fill=(211, 235, 248))
        d.ellipse((-100, 326, SCREEN_W + 100, 580), fill=(204, 233, 249))
        d.ellipse((188, 420, 452, 548), fill=(219, 241, 252))
        return img

    def _draw_speaker_icon(
        self,
        d: ImageDraw.ImageDraw,
        cx: int,
        cy: int,
        volume: int,
        color=(54, 151, 214),
    ) -> None:
        """矢量小喇叭（不依赖 emoji 字体），随音量点亮声波弧线。"""
        d.polygon(
            [
                (cx - 34, cy - 11),
                (cx - 18, cy - 11),
                (cx + 2, cy - 30),
                (cx + 2, cy + 30),
                (cx - 18, cy + 11),
                (cx - 34, cy + 11),
            ],
            fill=color,
            outline=OUTLINE,
        )
        d.line([(cx - 34, cy - 11), (cx - 18, cy - 11), (cx + 2, cy - 30)], fill=OUTLINE, width=3)
        d.line([(cx - 34, cy + 11), (cx - 18, cy + 11), (cx + 2, cy + 30)], fill=OUTLINE, width=3)
        if volume <= 0:
            d.line([(cx + 12, cy - 12), (cx + 30, cy + 12)], fill=(206, 72, 65), width=5)
            d.line([(cx + 30, cy - 12), (cx + 12, cy + 12)], fill=(206, 72, 65), width=5)
            return
        levels = 1 if volume <= 34 else (2 if volume <= 67 else 3)
        for i in range(levels):
            r = 18 + i * 13
            d.arc((cx + 2 - r, cy - r, cx + 2 + r, cy + r), start=-48, end=48, fill=color, width=4)

    def _draw_settings_tabs(self, d: ImageDraw.ImageDraw, active: str) -> None:
        """设置页顶部三个大标签：声音 / 蓝牙耳机 / 录屏。"""
        for box, label, tab, accent, shadow in (
            (BTN_SETTINGS_SOUND, "声音", "sound", (255, 231, 151), (222, 187, 101)),
            (BTN_SETTINGS_BLUETOOTH, "蓝牙耳机", "bluetooth", (157, 225, 248), (104, 182, 216)),
            (BTN_SETTINGS_RECORD, "录屏", "record", (255, 206, 200), (224, 154, 148)),
        ):
            on = active == tab
            _draw_cartoon_box(
                d, box, radius=20, fill=accent if on else (243, 249, 252),
                shadow=shadow if on else (183, 211, 229), width=3, shadow_offset=3,
            )
            cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
            self._draw_text_bold(d, (cx, cy - 1), label, self.font_24,
                                 fill=TEXT_DARK if on else TEXT_MUTED, anchor="mm")

    def _render_settings(self, snap: Dict, t: float) -> Image.Image:
        """设置页：顶部切换「声音」「蓝牙耳机」「录屏」，底部统一返回导盲。"""
        tab = snap.get("settings_tab", "sound")
        if tab == "bluetooth":
            return self._render_bluetooth_settings(snap, t)
        if tab == "record":
            return self._render_record_settings(snap, t)
        vol = max(0, min(100, int(snap.get("output_volume", 30))))
        img = self.settings_bg.copy()
        d = ImageDraw.Draw(img)

        self._draw_settings_tabs(d, "sound")

        # 左侧：倾听中的松果汪
        bob = int(round(math.sin(t * 3.0) * 3))
        sp = self.sprites.get("pup_listen") or self.sprites.get("pup_happy")
        if sp is not None:
            sp_s = sp.resize((190, 190), Image.Resampling.BILINEAR)
            img.paste(sp_s, (24, 88 + bob), sp_s)

        # 右侧：当前音量卡片
        _draw_cartoon_box(d, (240, 84, 616, 290), radius=26, fill=WHITE, shadow=(160, 207, 233), width=3, shadow_offset=4)
        self._draw_speaker_icon(d, 294, 152, vol)
        self._draw_text_bold(d, (448, 114), "当前音量", self.font_20, fill=TEXT_MUTED, anchor="mm")
        vol_color = (206, 72, 65) if vol == 0 else (32, 133, 194)
        vol_text = "静音" if vol == 0 else f"{vol}%"
        self._draw_text_bold(d, (448, 168), vol_text, self.font_48, fill=vol_color, anchor="mm")

        # 音量条（直观显示当前档位）
        sx0, sx1, sy = 280, 588, 242
        d.rounded_rectangle((sx0, sy - 10, sx1, sy + 10), radius=10, fill=(220, 237, 248), outline=(150, 192, 220), width=2)
        filled = max(0, min(sx1 - sx0, int((sx1 - sx0) * vol / 100.0)))
        if filled >= 20:
            d.rounded_rectangle((sx0, sy - 10, sx0 + filled, sy + 10), radius=10, fill=(64, 168, 226))
        kx = sx0 + int((sx1 - sx0) * vol / 100.0)
        d.ellipse((kx - 16, sy - 16, kx + 16, sy + 16), fill=WHITE, outline=(35, 126, 185), width=4)
        self._draw_text_bold(d, (sx0, 270), "小", self.font_16, fill=TEXT_MUTED, anchor="mm")
        self._draw_text_bold(d, (sx1, 270), "大", self.font_16, fill=TEXT_MUTED, anchor="mm")

        # 两个超大盲操按钮：每次 ±10%
        _draw_cartoon_box(d, BTN_VOL_DOWN, radius=24, fill=(255, 235, 194), shadow=(225, 196, 148), width=3, shadow_offset=4)
        self._draw_text_bold(d, (166, 353), "－ 小声", self.font_34, fill=TEXT_DARK, anchor="mm")
        _draw_cartoon_box(d, BTN_VOL_UP, radius=24, fill=(203, 244, 223), shadow=(148, 211, 177), width=3, shadow_offset=4)
        self._draw_text_bold(d, (474, 353), "＋ 大声", self.font_34, fill=TEXT_DARK, anchor="mm")

        # 底部返回按钮
        _draw_cartoon_box(d, BTN_SETTINGS_BACK, radius=24, fill=(194, 245, 212), shadow=(146, 204, 166), width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 439), "完成，返回导盲", self.font_26, fill=TEXT_DARK, anchor="mm")
        return img

    def _render_record_settings(self, snap: Dict, t: float) -> Image.Image:
        """板端录屏设置页：状态与剩余空间、启动自动录屏开关、手动开始/停止录屏。"""
        img = self.settings_bg.copy()
        d = ImageDraw.Draw(img)
        self._draw_settings_tabs(d, "record")

        rec_active = bool(snap.get("rec_active", False))
        auto_rec = bool(snap.get("auto_record", False))
        rec_muxing = bool(snap.get("rec_muxing", False))
        msg = str(snap.get("rec_message") or "本机存储录屏准备就绪")

        # 顶部状态与本机存储空间卡片
        _draw_cartoon_box(d, (24, 72, 616, 150), radius=22, fill=WHITE, shadow=(160, 207, 233), width=3, shadow_offset=4)
        if rec_active:
            blink = int(t * 2.5) % 2 == 0
            dot_col = (232, 54, 48) if blink else (255, 138, 130)
        elif rec_muxing:
            dot_col = (235, 162, 34)
        else:
            dot_col = (68, 178, 112)
        d.ellipse((42, 98, 66, 122), fill=dot_col, outline=OUTLINE, width=2)
        msg_font = self.font_20 if len(msg) <= 24 else self.font_18
        self._draw_text_bold(d, (80, 99), msg, msg_font, fill=TEXT_DARK, anchor="lm")
        self._draw_text_bold(
            d, (80, 128),
            "内容：640×480屏幕 + 独立摄像头大画面 + 你和AI的声音",
            self.font_16, fill=TEXT_MUTED, anchor="lm",
        )

        # 开关卡 1：启动松果汪时自动录屏
        auto_fill = (206, 246, 222) if auto_rec else WHITE
        auto_shadow = (146, 204, 166) if auto_rec else (183, 211, 229)
        _draw_cartoon_box(d, BTN_REC_AUTO_TOGGLE, radius=24, fill=auto_fill, shadow=auto_shadow, width=3, shadow_offset=4)
        self._draw_text_bold(d, (46, 198), "启动松果汪时自动录屏", self.font_26, fill=TEXT_DARK, anchor="lm")
        self._draw_text_bold(
            d, (46, 234),
            "进入导盲自动开录，退出自动保存至本机",
            self.font_18, fill=TEXT_MUTED, anchor="lm",
        )
        # 右侧拨动开关胶囊
        sw_box = (488, 190, 594, 236)
        sw_bg = (52, 186, 108) if auto_rec else (196, 208, 218)
        d.rounded_rectangle(sw_box, radius=23, fill=sw_bg, outline=OUTLINE, width=3)
        knob_x = 570 if auto_rec else 512
        d.ellipse((knob_x - 18, 195, knob_x + 18, 231), fill=WHITE, outline=OUTLINE, width=2)
        self._draw_text_bold(
            d, (526 if auto_rec else 556, 213),
            "开" if auto_rec else "关",
            self.font_18, fill=WHITE if auto_rec else TEXT_DARK, anchor="mm",
        )

        # 操作按钮 2：立即开始 / 停止并保存
        if rec_active:
            btn_fill, btn_shadow = (255, 206, 200), (225, 152, 146)
            btn_title = "● 停止录屏并保存 MP4"
            btn_sub = "停止后自动在后台合成，不耽误导盲"
            title_col = (182, 38, 32)
        else:
            btn_fill, btn_shadow = (255, 236, 180), (226, 194, 118)
            btn_title = "立即开始录屏"
            btn_sub = "录屏存于板端，可在网页控制台一键下载"
            title_col = TEXT_DARK
        _draw_cartoon_box(d, BTN_REC_MANUAL_TOGGLE, radius=24, fill=btn_fill, shadow=btn_shadow, width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 315), btn_title, self.font_26, fill=title_col, anchor="mm")
        self._draw_text_bold(d, (320, 350), btn_sub, self.font_16, fill=TEXT_MUTED, anchor="mm")

        _draw_cartoon_box(d, BTN_SETTINGS_BACK, radius=24, fill=(194, 245, 212), shadow=(146, 204, 166), width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 439), "完成，返回导盲", self.font_26, fill=TEXT_DARK, anchor="mm")
        return img

    def _render_bluetooth_settings(self, snap: Dict, t: float) -> Image.Image:
        """蓝牙耳机设置页：后台 BlueZ 配对/连接状态、候选设备列表、扫描与断开。"""
        img = self.settings_bg.copy()
        d = ImageDraw.Draw(img)
        self._draw_settings_tabs(d, "bluetooth")

        busy = str(snap.get("bt_busy", "") or "")
        devices = list(snap.get("bt_devices") or [])[:4]
        connected_mac = str(snap.get("bt_connected_mac", "") or "")
        target_mac = str(snap.get("bt_target_mac", "") or "")
        msg = str(snap.get("bt_message") or "蓝牙已开启")

        # 顶部状态胶囊
        _draw_cartoon_box(d, (24, 70, 616, 146), radius=24, fill=WHITE, shadow=(160, 207, 233), width=3, shadow_offset=4)
        if connected_mac:
            dot_col = (56, 192, 116)
        elif busy in ("scanning", "connecting", "disconnecting"):
            pulse = int(25 * (0.5 + 0.5 * math.sin(t * 7.0)))
            dot_col = (235, 160 + pulse, 45)
        elif snap.get("bt_ready"):
            dot_col = (70, 165, 225)
        else:
            dot_col = (224, 96, 88)
        r = 13 + (int(2 * math.sin(t * 6.0)) if busy == "scanning" else 0)
        d.ellipse((52 - r, 108 - r, 52 + r, 108 + r), fill=dot_col, outline=WHITE, width=2)
        font = self.font_24 if len(msg) <= 21 else self.font_20
        self._draw_text_bold(d, (84, 108), msg, font, fill=TEXT_DARK, anchor="lm")

        if devices:
            for i, dev in enumerate(devices):
                box = BTN_BT_DEVICE_ROWS[i]
                cy = (box[1] + box[3]) // 2
                mac = str(dev.get("mac", ""))
                connected = bool(dev.get("connected")) and (not connected_mac or mac == connected_mac)
                connecting = busy == "connecting" and mac == target_mac
                if connected:
                    fill, shadow = (203, 244, 223), (148, 211, 177)
                elif connecting:
                    fill, shadow = (255, 237, 176), (225, 198, 112)
                else:
                    fill, shadow = WHITE, (183, 211, 229)
                _draw_cartoon_box(d, box, radius=17, fill=fill, shadow=shadow, width=3, shadow_offset=3)
                dot_c = ((56, 185, 111) if connected else
                         ((224, 158, 34) if connecting else ((80, 160, 220) if dev.get("audio_hint") else TEXT_MUTED)))
                d.ellipse((45, cy - 7, 59, cy + 7), fill=dot_c, outline=OUTLINE, width=2)
                name = str(dev.get("name") or mac)[:16]
                self._draw_text_bold(d, (72, cy - 1), name, self.font_24, fill=TEXT_DARK, anchor="lm")
                if connected:
                    right_txt, right_col = "已连接", (25, 140, 85)
                elif connecting:
                    right_txt, right_col = "连接中…", (186, 115, 15)
                elif dev.get("paired"):
                    right_txt, right_col = "已配对", (54, 119, 177)
                else:
                    right_txt, right_col = "点按连接", (54, 119, 177)
                self._draw_text_bold(d, (600, cy - 1), right_txt, self.font_18, fill=right_col, anchor="rm")
        else:
            sp = self.sprites.get("pup_listen") or self.sprites.get("pup_happy")
            if sp is not None:
                sp_s = sp.resize((158, 158), Image.Resampling.BILINEAR)
                bob = int(round(math.sin(t * 3.0) * 3))
                img.paste(sp_s, (241, 156 + bob), sp_s)
            hint = "请让耳机进入配对模式" if snap.get("bt_ready") else "蓝牙正在初始化，请稍候"
            self._draw_text_bold(d, (320, 329), hint, self.font_20, fill=TEXT_MUTED, anchor="mm")

        # 底部操作按钮
        scanning = busy == "scanning"
        busy_other = busy in ("connecting", "disconnecting")
        _draw_cartoon_box(
            d, BTN_BT_SCAN, radius=21,
            fill=(178, 230, 248) if not (scanning or busy_other) else (218, 235, 243),
            shadow=(104, 182, 216) if not (scanning or busy_other) else (185, 208, 222),
            width=3, shadow_offset=4,
        )
        self._draw_text_bold(d, (164, 378), "正在扫描…" if scanning else "扫描设备",
                             self.font_24, fill=TEXT_DARK if not busy_other else TEXT_MUTED, anchor="mm")
        can_disc = bool(connected_mac) and not busy_other and not scanning
        _draw_cartoon_box(
            d, BTN_BT_DISCONNECT, radius=21,
            fill=(255, 226, 218) if can_disc else (236, 240, 243),
            shadow=(225, 168, 156) if can_disc else (205, 214, 221),
            width=3, shadow_offset=4,
        )
        self._draw_text_bold(d, (466, 378), "断开连接", self.font_24,
                             fill=(170, 58, 48) if can_disc else TEXT_MUTED, anchor="mm")

        _draw_cartoon_box(d, BTN_SETTINGS_BACK, radius=24, fill=(194, 245, 212), shadow=(146, 204, 166), width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 439), "完成，返回导盲", self.font_26, fill=TEXT_DARK, anchor="mm")
        return img

    def _render_record_settings(self, snap: Dict, t: float) -> Image.Image:
        """板端录屏设置页：状态与剩余空间、启动自动录屏开关、手动开始/停止录屏。"""
        img = self.settings_bg.copy()
        d = ImageDraw.Draw(img)
        self._draw_settings_tabs(d, "record")

        rec_active = bool(snap.get("rec_active", False))
        auto_rec = bool(snap.get("auto_record", False))
        rec_muxing = bool(snap.get("rec_muxing", False))
        msg = str(snap.get("rec_message") or "本机存储录屏准备就绪")

        # 顶部状态与本机存储空间卡片
        _draw_cartoon_box(d, (24, 72, 616, 150), radius=22, fill=WHITE, shadow=(160, 207, 233), width=3, shadow_offset=4)
        if rec_active:
            blink = int(t * 2.5) % 2 == 0
            dot_col = (232, 54, 48) if blink else (255, 138, 130)
        elif rec_muxing:
            dot_col = (235, 162, 34)
        else:
            dot_col = (68, 178, 112)
        d.ellipse((42, 98, 66, 122), fill=dot_col, outline=OUTLINE, width=2)
        msg_font = self.font_20 if len(msg) <= 24 else self.font_18
        self._draw_text_bold(d, (80, 99), msg, msg_font, fill=TEXT_DARK, anchor="lm")
        self._draw_text_bold(
            d, (80, 128),
            "内容：640×480屏幕 + 独立摄像头大画面 + 你和AI的声音",
            self.font_16, fill=TEXT_MUTED, anchor="lm",
        )

        # 开关卡 1：启动松果汪时自动录屏
        auto_fill = (206, 246, 222) if auto_rec else WHITE
        auto_shadow = (146, 204, 166) if auto_rec else (183, 211, 229)
        _draw_cartoon_box(d, BTN_REC_AUTO_TOGGLE, radius=24, fill=auto_fill, shadow=auto_shadow, width=3, shadow_offset=4)
        self._draw_text_bold(d, (46, 198), "启动松果汪时自动录屏", self.font_26, fill=TEXT_DARK, anchor="lm")
        self._draw_text_bold(
            d, (46, 234),
            "进入导盲自动开录，退出自动保存至本机",
            self.font_18, fill=TEXT_MUTED, anchor="lm",
        )
        # 右侧拨动开关胶囊
        sw_box = (488, 190, 594, 236)
        sw_bg = (52, 186, 108) if auto_rec else (196, 208, 218)
        d.rounded_rectangle(sw_box, radius=23, fill=sw_bg, outline=OUTLINE, width=3)
        knob_x = 570 if auto_rec else 512
        d.ellipse((knob_x - 18, 195, knob_x + 18, 231), fill=WHITE, outline=OUTLINE, width=2)
        self._draw_text_bold(
            d, (526 if auto_rec else 556, 213),
            "开" if auto_rec else "关",
            self.font_18, fill=WHITE if auto_rec else TEXT_DARK, anchor="mm",
        )

        # 操作按钮 2：立即开始 / 停止并保存
        if rec_active:
            btn_fill, btn_shadow = (255, 206, 200), (225, 152, 146)
            btn_title = "● 停止录屏并保存 MP4"
            btn_sub = "停止后自动在后台合成，不耽误导盲"
            title_col = (182, 38, 32)
        else:
            btn_fill, btn_shadow = (255, 236, 180), (226, 194, 118)
            btn_title = "立即开始录屏"
            btn_sub = "录屏存于板端，可在网页控制台一键下载"
            title_col = TEXT_DARK
        _draw_cartoon_box(d, BTN_REC_MANUAL_TOGGLE, radius=24, fill=btn_fill, shadow=btn_shadow, width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 315), btn_title, self.font_26, fill=title_col, anchor="mm")
        self._draw_text_bold(d, (320, 350), btn_sub, self.font_16, fill=TEXT_MUTED, anchor="mm")

        _draw_cartoon_box(d, BTN_SETTINGS_BACK, radius=24, fill=(194, 245, 212), shadow=(146, 204, 166), width=3, shadow_offset=4)
        self._draw_text_bold(d, (320, 439), "完成，返回导盲", self.font_26, fill=TEXT_DARK, anchor="mm")
        return img

    def _draw_text_bold(
        self,
        d: ImageDraw.ImageDraw,
        xy: Tuple[int, int],
        text: str,
        font: ImageFont.ImageFont,
        fill=TEXT_DARK,
        anchor: str = "la",
        stroke: int = 0,
        stroke_fill=WHITE,
    ) -> None:
        img = getattr(d, "_image", None)
        if img is None:
            # 兼容非标准 ImageDraw 对象
            d.text(
                xy, text, font=font, fill=fill, anchor=anchor,
                stroke_width=stroke, stroke_fill=stroke_fill,
            )
            return

        key = (text, id(font), fill, anchor, stroke, stroke_fill)
        entry = self._text_sprite_cache.get(key)
        if entry is None:
            # 用与 d.text 相同的锚点/描边参数量出文字包围盒；此时一次性光栅化，
            # 主循环后续只粘贴小 RGBA 精灵，不再触发 FreeType/HarfBuzz 排字。
            probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
            bbox = probe.textbbox((0, 0), text, font=font, anchor=anchor, stroke_width=stroke)
            x0, y0, x1, y1 = (int(v) for v in bbox)
            w, h = max(1, x1 - x0), max(1, y1 - y0)
            sprite = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            sd = ImageDraw.Draw(sprite)
            if stroke > 0:
                sd.text(
                    (-x0, -y0), text, font=font, fill=fill, anchor=anchor,
                    stroke_width=stroke, stroke_fill=stroke_fill,
                )
            else:
                sd.text((-x0, -y0), text, font=font, fill=fill, anchor=anchor)
            entry = (sprite, x0, y0)
            if len(self._text_sprite_cache) >= 512:
                self._text_sprite_cache.clear()
            self._text_sprite_cache[key] = entry

        sprite, dx, dy = entry
        img.paste(sprite, (int(xy[0]) + dx, int(xy[1]) + dy), sprite)

    def _read_pip_frame(self) -> Optional[Image.Image]:
        try:
            st = PIP_SHM_PATH.stat()
            # 超过 3 秒没更新说明摄像头已重启或异常退出，不再继续展示僵死的旧画面
            if (time.time() - st.st_mtime) > 3.0:
                self._last_pip_img = None
                self._last_pip_mtime = 0.0
                return None
            if st.st_mtime != self._last_pip_mtime and st.st_size == PIP_WIDTH * PIP_HEIGHT * 3:
                raw = PIP_SHM_PATH.read_bytes()
                if len(raw) == PIP_WIDTH * PIP_HEIGHT * 3:
                    self._last_pip_img = Image.frombytes("RGB", (PIP_WIDTH, PIP_HEIGHT), raw)
                    self._last_pip_mtime = st.st_mtime
        except OSError:
            self._last_pip_img = None
            self._last_pip_mtime = 0.0
            return None
        return self._last_pip_img

    def _pick_sprite(self, snap: Dict, t: float) -> Tuple[str, str]:
        """返回 (sprite_name, theme_key)。"""
        if snap["connection"] in ("waking", "connecting"):
            return "pup_sleepy", "waking"
        level = snap["level"]
        if level == "danger":
            return "pup_danger", "danger"
        if level == "caution":
            return "pup_caution", "caution"
        if snap["is_speaking"]:
            # 说话时在开心大眼与弯弯笑眼之间轻快切换
            return ("pup_blink" if int(t * 4.5) % 2 == 0 else "pup_happy"), "safe"
        if snap["is_listening"]:
            return "pup_listen", "safe"
        # 安全巡航：每 3.6 秒自然眨眼 0.18 秒
        if (t % 3.6) < 0.18:
            return "pup_blink", "safe"
        return "pup_happy", "safe"

    def _render_sos(self, snap: Dict, t: float) -> Image.Image:
        if t - self._settings_ts > 2.0:
            self._settings = load_settings()
            self._settings_ts = t
        cfg = self._settings

        img = self.sos_bg.copy()
        d = ImageDraw.Draw(img)

        # 顶栏大字标题（供路人远看）
        self._draw_text_bold(d, (SCREEN_W // 2, 33), "视障人士出行 · 请多关照 (SOS)", self.font_26, fill=WHITE, anchor="mm", stroke=1, stroke_fill=OUTLINE)

        # 左侧抱爱心小狗 + 呼吸弹跳
        bob = int(round(math.sin(t * 3.0) * 3))
        sp = self.sprites.get("pup_sos") or self.sprites.get("pup_happy")
        if sp is not None:
            sp_s = sp.resize((220, 220), Image.Resampling.BILINEAR)
            img.paste(sp_s, (20, 92 + bob), sp_s)

        # 漂浮小爱心
        hy = 88 + int(math.sin(t * 4.0) * 5)
        _draw_heart(d, 218, hy, 1.0, fill=(255, 92, 92))
        _draw_heart(d, 44, hy + 18, 0.75, fill=(255, 138, 148))

        # 右侧高对比度联系信息大卡
        _draw_cartoon_box(d, (254, 84, 624, 376), radius=22, fill=WHITE, shadow=(242, 206, 198), width=3)

        self._draw_text_bold(d, (274, 102), "紧急联系人", self.font_18, fill=TEXT_MUTED)
        self._draw_text_bold(d, (274, 128), str(cfg.get("contact_name", "家人")), self.font_30, fill=TEXT_DARK)

        d.line((274, 174, 604, 174), fill=(242, 226, 212), width=2)

        self._draw_text_bold(d, (274, 186), "紧急电话（请帮忙拨打）", self.font_18, fill=TEXT_MUTED)
        self._draw_text_bold(d, (274, 214), str(cfg.get("contact_phone", "138-0000-8888")), self.font_34, fill=(214, 42, 38))

        d.line((274, 266, 604, 266), fill=(242, 226, 212), width=2)

        note_lines = _wrap_cn(str(cfg.get("wearer_note", "")), 16)
        ny = 278
        for ln in note_lines[:2]:
            self._draw_text_bold(d, (274, ny), ln, self.font_18, fill=TEXT_DARK)
            ny += 26

        # 推送状态胶囊
        status_txt = snap.get("sos_notified") or snap.get("sos_reason") or "紧急联系卡已开启"
        _draw_cartoon_box(d, (272, 332, 606, 364), radius=14, fill=(255, 232, 226), shadow=None, width=2)
        self._draw_text_bold(d, (439, 348), status_txt[:18], self.font_16, fill=(196, 46, 42), anchor="mm")

        # 底部超大返回按钮
        _draw_cartoon_box(d, (16, 404, 624, 466), radius=24, fill=(194, 245, 212), shadow=(156, 214, 178), width=3)
        self._draw_text_bold(d, (SCREEN_W // 2, 435), "点击此处返回导盲画面", self.font_24, fill=TEXT_DARK, anchor="mm")
        return img

    def _static_layer(self, theme_key: str, show_pip: bool, has_tl: bool) -> Image.Image:
        """静态装饰层：主题背景 + 所有不会逐帧变化的底框/外壳，只画一次并缓存。

        这些圆角描边盒子原本每帧都要重画（一次 _draw_cartoon_box 要画阴影+描边+填充），
        缓存后每帧只需 copy（~1ms），渲染耗时约减半，把 CPU 让给 O5 的实时音频。
        """
        key = (theme_key, bool(show_pip), bool(has_tl))
        cached = self._static_cache.get(key)
        if cached is not None:
            return cached

        th = THEMES[theme_key]
        img = self.bg_cache[theme_key].copy()
        d = ImageDraw.Draw(img)

        # 顶部：模式胶囊 / 主状态胶囊 / 设置 / 退出
        _draw_cartoon_box(d, (14, 12, 182, 52), radius=18, fill=CREAM, shadow=th["shadow"], width=3, shadow_offset=3)
        _draw_cartoon_box(d, (192, 12, 488, 52), radius=18, fill=th["pill_bg"], shadow=th["shadow"], width=3, shadow_offset=3)
        _draw_cartoon_box(d, BTN_SETTINGS, radius=16, fill=(226, 241, 255), shadow=th["shadow"], width=3, shadow_offset=3)
        _draw_cartoon_box(d, BTN_EXIT, radius=16, fill=(255, 236, 230), shadow=th["shadow"], width=3, shadow_offset=3)

        # 左侧方向卡
        _draw_cartoon_box(d, (16, 74, 182, 182), radius=20, fill=CREAM, shadow=th["shadow"], width=3, shadow_offset=4)

        # 左下：实景画中画卡 或 避障统计卡
        _draw_cartoon_box(
            d, BTN_PIP_BOX, radius=18,
            fill=WHITE if show_pip else CREAM,
            shadow=th["shadow"], width=3, shadow_offset=4,
        )

        # 右侧守护面板（红绿灯模式时还会多一个灯壳）
        _draw_cartoon_box(d, (466, 74, 622, 318), radius=22, fill=CREAM, shadow=th["shadow"], width=3, shadow_offset=4)
        if has_tl:
            d.rounded_rectangle((508, 112, 580, 272), radius=24, fill=OUTLINE)

        # 字幕气泡 + 指向小狗的小三角
        _draw_cartoon_box(d, (16, 334, 624, 402), radius=22, fill=WHITE, shadow=th["shadow"], width=3, shadow_offset=4)
        d.polygon([(308, 336), (320, 322), (332, 336)], fill=WHITE)
        d.line([(308, 334), (320, 321), (332, 334)], fill=OUTLINE, width=3)

        # 底部三大盲操按钮
        _draw_cartoon_box(d, BTN_MODE, radius=20, fill=(208, 238, 255), shadow=th["shadow"], width=3, shadow_offset=3)
        _draw_cartoon_box(d, BTN_PIP, radius=20, fill=(255, 240, 184), shadow=th["shadow"], width=3, shadow_offset=3)
        _draw_cartoon_box(d, BTN_SOS, radius=20, fill=(255, 198, 192), shadow=th["shadow"], width=3, shadow_offset=3)

        # 主题切换/窗口开关会换 key，缓存上限很小，避免吃内存
        if len(self._static_cache) >= 8:
            self._static_cache.clear()
        self._static_cache[key] = img
        return img

    def render(self, snap: Dict) -> Image.Image:
        t = time.monotonic()
        if snap.get("sos_active"):
            return self._render_sos(snap, t)
        if snap.get("settings_open"):
            return self._render_settings(snap, t)

        sprite_name, theme_key = self._pick_sprite(snap, t)
        th = THEMES[theme_key]
        # 静态装饰（胶囊/卡片/气泡/底部按钮的底框）只画一次并缓存，
        # 每帧只在其副本上叠加会变的内容，渲染耗时约减半。
        has_tl = (snap.get("traffic_light", "none") != "none"
                  or snap["nav_mode"] == "crossing")
        img = self._static_layer(theme_key, bool(snap.get("show_pip", True)), has_tl).copy()
        d = ImageDraw.Draw(img)

        # 危险状态脉冲外框
        if theme_key == "danger" and int(t * 4) % 2 == 0:
            d.rounded_rectangle((4, 4, SCREEN_W - 5, SCREEN_H - 5), radius=18, outline=(232, 62, 54), width=6)

        # ===== 1. 顶部卡通状态栏 =====
        # 左：模式胶囊（底框已在静态层）
        _draw_paw(d, 36, 33, s=1.0, color=th["accent"])
        self._draw_text_bold(d, (54, 32), snap["nav_mode_label"], self.font_20, fill=TEXT_DARK, anchor="lm")

        # 中：主状态胶囊
        dot_color = (42, 186, 98) if snap["connection"] == "ready" else ((235, 62, 54) if snap["connection"] == "error" else (240, 165, 30))
        pulse = 8 if (snap["connection"] == "ready" and int(t * 2) % 2 == 0) else 6
        d.ellipse((212 - pulse, 32 - pulse, 212 + pulse, 32 + pulse), fill=dot_color, outline=OUTLINE, width=2)

        if snap["connection"] != "ready":
            header_txt = snap["connection_detail"][:12]
        elif snap["level"] == "danger":
            header_txt = f"危险! {snap['category_label']}"
        elif snap["level"] == "caution":
            header_txt = f"注意 · {snap['category_label']}"
        elif snap["is_speaking"]:
            header_txt = "小松果播报中..."
        elif snap["is_listening"]:
            header_txt = "在听你说话哦~"
        else:
            header_txt = "前方畅通 · 安心走"
        if snap.get("rec_active"):
            self._draw_text_bold(d, (228, 32), header_txt[:10], self.font_18, fill=TEXT_DARK, anchor="lm")
        else:
            self._draw_text_bold(d, (228, 32), header_txt, self.font_20, fill=TEXT_DARK, anchor="lm")

        # 右中：声音设置入口（底框已在静态层）
        self._draw_text_bold(d, (525, 32), "设置", self.font_18, fill=TEXT_DARK, anchor="mm")

        # 正在录屏时在主状态胶囊右侧显示小巧闪烁 REC 徽章，一眼确认已开录
        if snap.get("rec_active"):
            rec_on = int(t * 2) % 2 == 0
            d.rounded_rectangle((426, 20, 480, 44), radius=10, fill=(228, 52, 46))
            d.ellipse((432, 27, 442, 37), fill=WHITE if rec_on else (255, 160, 152))
            self._draw_text_bold(d, (446, 32), "REC", self.font_16, fill=WHITE, anchor="lm")

        # 右：退出按钮（底框已在静态层）
        self._draw_text_bold(d, (595, 32), "退出", self.font_18, fill=TEXT_DARK, anchor="mm")

        # ===== 2. 中间主角：松果汪卡通精灵 =====
        bob = int(round(math.sin(t * 3.2) * 4))
        wiggle = int(round(math.sin(t * 14.0) * 3)) if theme_key == "danger" else 0
        # 地面小影子
        sw = 68 - bob
        d.ellipse((320 - sw, 304, 320 + sw, 324), fill=th["shadow"])
        sp = self.sprites.get(sprite_name) or self.sprites.get("pup_happy")
        if sp is not None:
            img.paste(sp, (196 + wiggle, 68 + bob), sp)

        # 装饰小星光 / 倾听波纹 / 睡眠 Zzz
        if theme_key == "safe":
            if int(t * 2.5) % 2 == 0:
                _draw_sparkle(d, 434, 96 + bob, 11, (255, 224, 92))
                _draw_sparkle(d, 206, 114 - bob, 8, (255, 186, 198))
            if snap["is_listening"]:
                for k in range(2):
                    r = 14 + k * 10 + int((t * 18) % 8)
                    d.arc((412 - r, 92 - r, 412 + r, 92 + r), start=-50, end=50, fill=(76, 178, 128), width=3)
        elif theme_key == "waking":
            zy = 94 - int((t * 12) % 16)
            self._draw_text_bold(d, (426, zy), "Zzz", self.font_20, fill=(134, 108, 218), stroke=2, stroke_fill=WHITE)

        # ===== 3. 左侧：方向卡 + 圆角实时画中画 =====
        dir_map = {
            "straight": ("直行", (56, 182, 108)),
            "left": ("靠左绕行", (242, 152, 24)),
            "right": ("靠右绕行", (242, 152, 24)),
            "stop": ("立刻停步", (232, 62, 54)),
        }
        dir_label, dir_col = dir_map.get(snap["direction"], ("直行", (56, 182, 108)))
        # 方向卡底框已在静态层
        _draw_direction_arrow(d, 99, 114, snap["direction"], dir_col)
        self._draw_text_bold(d, (99, 160), dir_label, self.font_20, fill=TEXT_DARK, anchor="mm")

        # 左下：实时摄像头画中画（或预警统计卡）
        if snap.get("show_pip", True):
            # 画中画卡片底框已在静态层
            pip_im = self._read_pip_frame()
            if pip_im is not None:
                img.paste(pip_im, (22, 200), self.pip_mask)
            else:
                d.rounded_rectangle((22, 200, 22 + PIP_WIDTH, 200 + PIP_HEIGHT), radius=14, fill=(240, 236, 228))
                self._draw_text_bold(d, (98, 256), "相机预热中", self.font_16, fill=TEXT_MUTED, anchor="mm")
            # LIVE 小红点角标
            d.rounded_rectangle((26, 204, 88, 226), radius=9, fill=(52, 42, 36))
            d.ellipse((32, 211, 40, 219), fill=(255, 86, 78))
            self._draw_text_bold(d, (46, 215), "实景", self.font_16, fill=WHITE, anchor="lm")
        else:
            # 统计卡底框已在静态层
            _draw_paw(d, 99, 238, s=1.8, color=th["accent"])
            self._draw_text_bold(d, (99, 278), f"已避障 {snap['hazard_count']} 次", self.font_18, fill=TEXT_DARK, anchor="mm")
            self._draw_text_bold(d, (99, 302), "点此开实景窗", self.font_16, fill=TEXT_MUTED, anchor="mm")

        # ===== 4. 右侧：卡通红绿灯挂件 / 守护信息卡 =====
        tl = snap.get("traffic_light", "none")
        if tl != "none" or snap["nav_mode"] == "crossing":
            # 右侧面板底框与红绿灯外壳已在静态层
            self._draw_text_bold(d, (544, 94), "红绿灯监测", self.font_18, fill=TEXT_DARK, anchor="mm")
            lamps = [
                ("red", 142, (255, 76, 70), (112, 68, 62)),
                ("yellow", 192, (255, 206, 56), (112, 98, 62)),
                ("green", 242, (62, 214, 118), (64, 108, 78)),
            ]
            for cname, ly, on_c, off_c in lamps:
                is_on = (tl == cname)
                r = 19 if is_on else 17
                if is_on and int(t * 4) % 2 == 0:
                    d.ellipse((544 - r - 4, ly - r - 4, 544 + r + 4, ly + r + 4), fill=(255, 244, 214))
                d.ellipse((544 - r, ly - r, 544 + r, ly + r), fill=on_c if is_on else off_c)
                if is_on:
                    d.ellipse((534, ly - 11, 542, ly - 3), fill=WHITE)
            tl_txt = {"red": "红灯停!", "yellow": "黄灯等", "green": "绿灯行"}.get(tl, "观察中...")
            tl_col = {"red": (222, 52, 46), "yellow": (214, 134, 16), "green": (36, 162, 86)}.get(tl, TEXT_MUTED)
            self._draw_text_bold(d, (544, 294), tl_txt, self.font_20, fill=tl_col, anchor="mm")
        else:
            # 右侧守护面板底框已在静态层
            # 守护盾牌小徽章
            cx, cy = 544, 132
            d.polygon([(cx, cy - 34), (cx + 30, cy - 20), (cx + 24, cy + 16), (cx, cy + 34), (cx - 24, cy + 16), (cx - 30, cy - 20)], fill=th["pill_bg"], outline=OUTLINE)
            _draw_heart(d, cx, cy - 4, s=1.05, fill=th["accent"])
            self._draw_text_bold(d, (544, 186), "松果汪守护中", self.font_20, fill=TEXT_DARK, anchor="mm")
            d.line((486, 206, 602, 206), fill=(238, 224, 204), width=2)
            self._draw_text_bold(d, (544, 228), f"避障预警: {snap['hazard_count']}次", self.font_18, fill=TEXT_DARK, anchor="mm")
            self._draw_text_bold(d, (544, 256), f"行动指令: {snap['tool_call_count']}次", self.font_18, fill=TEXT_MUTED, anchor="mm")
            self._draw_text_bold(d, (544, 292), "直接开口提问", self.font_16, fill=th["accent"], anchor="mm")

        # ===== 5. 卡通播报字幕气泡 =====
        # 气泡底框与指向小狗的小三角已在静态层
        tip = snap.get("short_tip", "") or "松果汪正在守护你的每一步"
        tip_font = self.font_26 if len(tip) <= 18 else self.font_20
        self._draw_text_bold(d, (SCREEN_W // 2, 368), tip, tip_font, fill=TEXT_DARK, anchor="mm")

        # ===== 6. 底部三大盲操圆角按钮 =====
        # 底部按钮底框已在静态层
        self._draw_text_bold(d, (112, 441), "切换场景模式", self.font_20, fill=TEXT_DARK, anchor="mm")

        pip_txt = "实景小窗: 开" if snap.get("show_pip", True) else "实景小窗: 关"
        self._draw_text_bold(d, (316, 441), pip_txt, self.font_20, fill=TEXT_DARK, anchor="mm")

        self._draw_text_bold(d, (524, 441), "SOS 联系卡", self.font_20, fill=(186, 36, 32), anchor="mm")

        return img
