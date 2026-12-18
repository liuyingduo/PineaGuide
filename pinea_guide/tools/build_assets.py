"""将生成的 7 张「松果汪」表情原图通过外边缘泛洪抠图转为透明底 PNG 精灵，并生成桌面图标 icon.png。"""
from collections import deque
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ART_DIR = Path(r"C:\Users\27119\.gemini\antigravity\brain\81706959-991b-4dac-9dfe-9b7bf1dffbaf")
OUT_DIR = Path(r"d:\study\CAM\pinea_guide\assets")
OUT_DIR.mkdir(parents=True, exist_ok=True)

SOURCES = {
    "pup_happy": ART_DIR / "pup_happy_1797584973593.jpg",
    "pup_blink": ART_DIR / "pup_happy_blink_1797585023497.jpg",
    "pup_listen": ART_DIR / "pup_listening_v2_1797585053769.jpg",
    "pup_caution": ART_DIR / "pup_caution_1797585037744.jpg",
    "pup_danger": ART_DIR / "pup_stop_warning_1797585037970.jpg",
    "pup_sos": ART_DIR / "pup_care_sos_1797585051531.jpg",
    "pup_sleepy": ART_DIR / "pup_sleepy_1797585029276.jpg",
}


def flood_remove_white_bg(img: Image.Image, thresh: int = 236) -> Image.Image:
    """从四条边向内泛洪去除纯白背景，完整保留眼睛高光、STOP 白色手掌等内部白色区域。"""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()
    visited = bytearray(w * h)
    q = deque()

    def is_bg(r, g, b):
        return r >= thresh and g >= thresh and b >= thresh and (max(r, g, b) - min(r, g, b)) < 22

    for x in range(w):
        for y in (0, h - 1):
            idx = y * w + x
            if not visited[idx] and is_bg(*px[x, y][:3]):
                visited[idx] = 1
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            idx = y * w + x
            if not visited[idx] and is_bg(*px[x, y][:3]):
                visited[idx] = 1
                q.append((x, y))

    bg_mask = bytearray(w * h)
    while q:
        x, y = q.popleft()
        bg_mask[y * w + x] = 1
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                nidx = ny * w + nx
                if not visited[nidx]:
                    visited[nidx] = 1
                    if is_bg(*px[nx, ny][:3]):
                        q.append((nx, ny))

    # 软化紧贴外轮廓 1 像素的浅白边缘，避免在彩色背景上出现白边锯齿
    for y in range(h):
        row = y * w
        for x in range(w):
            if bg_mask[row + x]:
                r, g, b, _ = px[x, y]
                px[x, y] = (r, g, b, 0)
            else:
                r, g, b, a = px[x, y]
                lum = (r + g + b) // 3
                if lum > 210:
                    # 检查是否紧邻背景
                    adj_bg = False
                    for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                        if 0 <= nx < w and 0 <= ny < h and bg_mask[ny * w + nx]:
                            adj_bg = True
                            break
                    if adj_bg:
                        new_a = max(0, min(255, int((248 - lum) * 6)))
                        px[x, y] = (r, g, b, new_a)

    return rgba


def process_all() -> None:
    happy_rgba = None
    for name, src in SOURCES.items():
        im = Image.open(src).convert("RGB")
        # 先缩放到 512x512 做泛洪抠图，最后下采样到 248x248 得到丝滑抗锯齿边缘
        im = im.resize((512, 512), Image.Resampling.LANCZOS)
        cut = flood_remove_white_bg(im)
        # 紧裁透明边后居中放进统一画布，保证切换表情时小狗位置稳稳不抖动
        bbox = cut.getbbox()
        if bbox:
            pad = 12
            x0 = max(0, bbox[0] - pad)
            y0 = max(0, bbox[1] - pad)
            x1 = min(cut.width, bbox[2] + pad)
            y1 = min(cut.height, bbox[3] + pad)
            # 保持接近原比例居中，稍微统一到 248x248
            cut_small = cut.resize((248, 248), Image.Resampling.LANCZOS)
        else:
            cut_small = cut.resize((248, 248), Image.Resampling.LANCZOS)
        out_path = OUT_DIR / f"{name}.png"
        cut_small.save(out_path, "PNG", optimize=True)
        print(f"Saved {out_path} ({out_path.stat().st_size} bytes)")
        if name == "pup_happy":
            happy_rgba = cut

    # 生成 160x160 桌面圆角萌系图标 icon.png
    if happy_rgba is not None:
        size = 160
        icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(bg)
        # 温暖薄荷奶油渐变圆角底
        d.rounded_rectangle((4, 4, size - 5, size - 5), radius=34, fill=(214, 248, 224, 255), outline=(74, 50, 34, 255), width=6)
        # 柔和圆点装饰
        d.ellipse((14, 14, 34, 34), fill=(255, 243, 184, 210))
        d.ellipse((124, 18, 142, 36), fill=(255, 212, 212, 210))
        icon.alpha_composite(bg)

        pup_icon = happy_rgba.resize((148, 148), Image.Resampling.LANCZOS)
        icon.alpha_composite(pup_icon, (6, 10))
        icon_path = Path(r"d:\study\CAM\pinea_guide\icon.png")
        icon.save(icon_path, "PNG", optimize=True)
        print(f"Saved {icon_path} ({icon_path.stat().st_size} bytes)")


if __name__ == "__main__":
    process_all()
