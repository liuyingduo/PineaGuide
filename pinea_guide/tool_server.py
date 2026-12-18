"""本地 HTTP 自定义工具服务 + 浏览器监控/配置面板（127.0.0.1:8765 / 0.0.0.0:8765）。

供 MiniCPM-o 5 前台通过 Function Call 直接调用：
- POST /tool/guide_state    更新安全/注意/危险状态、障碍类型、绕行方向与简短提示
- POST /tool/traffic_light  更新红绿灯状态（红/黄/绿/无）与通行建议
- POST /tool/sos            触发紧急联系卡 + 可选 Webhook 通知家属
- POST /tool/mode           切换导盲场景模式（巡航/过马路/室内）

同时提供 GET / 网页控制台，方便开发者与评委查看实时识别日志和配置紧急联系人。
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Tuple

from config import TOOL_SERVER_HOST, TOOL_SERVER_PORT, load_settings, save_settings
from state import MODE_LABELS, StateStore


def _send_sos_webhook(reason: str, settings: dict) -> str:
    url = (settings.get("sos_webhook_url") or "").strip()
    if not url:
        return "板端已记录（未配置家属推送 Webhook）"

    contact = settings.get("contact_name", "家人")
    text = f"【松果汪导盲紧急求助】\n触发原因：{reason}\n联系人：{contact}\n请尽快联系佩戴者确认安全！"
    # 兼容飞书 / 钉钉 / 企业微信 / 通用 JSON Webhook
    if "feishu.cn" in url or "larksuite.com" in url:
        body = {"msg_type": "text", "content": {"text": text}}
    elif "dingtalk.com" in url or "qyapi.weixin.qq.com" in url:
        body = {"msgtype": "text", "text": {"content": text}}
    else:
        body = {"title": "松果汪导盲紧急求助", "body": text, "reason": reason}

    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if 200 <= resp.status < 300:
                return "已向家属推送紧急提醒"
            return f"推送返回 HTTP {resp.status}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return f"推送未送达（{exc.__class__.__name__}），已切至联系卡"


DASHBOARD_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>松果汪 · 导盲小助手控制台</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
         background: #fff9f0; color: #4a3222; max-width: 780px; margin: 20px auto; padding: 0 16px; }
  .card { background: #fff; border: 2px solid #4a3222; border-radius: 18px; padding: 16px 20px;
          margin-bottom: 16px; box-shadow: 4px 4px 0 #f2d8b3; }
  h1 { margin: 0 0 8px; font-size: 22px; }
  h2 { margin: 0 0 10px; font-size: 16px; }
  .pill { display: inline-block; padding: 4px 12px; border-radius: 999px; font-weight: 700;
          border: 2px solid #4a3222; margin-right: 8px; font-size: 13px; }
  .safe { background: #c9f7dc; } .caution { background: #ffe999; } .danger { background: #ffb8b1; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; margin: 10px 0; }
  button { border: 2px solid #4a3222; border-radius: 12px; padding: 8px 14px; font-weight: 700;
           background: #ffe08a; color: #4a3222; cursor: pointer; }
  button:hover { filter: brightness(0.96); }
  input { border: 2px solid #d5bfa3; border-radius: 10px; padding: 8px 10px; width: 100%;
          box-sizing: border-box; margin: 4px 0 10px; font-size: 14px; }
  .log { font-family: ui-monospace, monospace; font-size: 12px; background: #fffdf8;
         border: 1px dashed #c9b092; border-radius: 10px; padding: 10px; max-height: 280px; overflow: auto; }
  .log div { padding: 4px 0; border-bottom: 1px solid #f4eadb; }
</style>
</head>
<body>
  <div class="card">
    <h1>🐾 松果汪 · 盲人智能导盲控制台</h1>
    <div id="status">加载中...</div>
    <div class="row">
      <button onclick="sim('safe','clear','straight','前方人行道畅通，请放心直行')">🟢 演示：畅通</button>
      <button onclick="sim('caution','stairs','left','前方2米有下台阶，请靠左慢行')">🟡 演示：台阶</button>
      <button onclick="sim('danger','vehicle','stop','停步！前方有占道电动车')">🔴 演示：危险</button>
      <button onclick="simTL('red',false,'红灯亮起，请原地等待')">🚦 红灯</button>
      <button onclick="simTL('green',true,'绿灯亮了，可安全通过')">🚦 绿灯</button>
      <button onclick="simSOS()">🆘 紧急联系卡</button>
    </div>
  </div>
  <div class="card">
    <h2>📋 实时出行识别与行动日志（可复现记录）</h2>
    <div id="logs" class="log">暂无记录</div>
  </div>
  <div class="card">
    <h2>⚙️ 紧急联系卡与家属推送配置</h2>
    <label>紧急联系人姓名</label><input id="contact_name" />
    <label>紧急联系电话</label><input id="contact_phone" />
    <label>屏幕提示语</label><input id="wearer_note" />
    <label>家属通知 Webhook（飞书 / 钉钉 / 企业微信机器人，可选）</label><input id="sos_webhook_url" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." />
    <button onclick="saveCfg()">💾 保存设置</button> <span id="saveMsg"></span>
  </div>
<script>
async function refresh() {
  const r = await fetch('/api/status'); const d = await r.json();
  const s = d.state;
  document.getElementById('status').innerHTML =
    `<span class="pill ${s.level}">${s.level.toUpperCase()} · ${s.category_label}</span>` +
    `<span class="pill">${s.nav_mode_label}</span>` +
    `<span class="pill">连接: ${s.connection}</span>` +
    `<span class="pill">工具调用: ${s.tool_call_count} 次</span>` +
    `<p style="margin:10px 0 0;font-size:16px"><b>当前提示：</b>${s.short_tip}</p>`;
  document.getElementById('logs').innerHTML = d.events.slice().reverse().map(e =>
    `<div><b>${e.ts}</b> [${e.type}/${e.source||''}] ${e.tip||e.reason||e.mode||''}</div>`
  ).join('') || '暂无记录';
}
async function loadCfg() {
  const r = await fetch('/api/settings'); const c = await r.json();
  ['contact_name','contact_phone','wearer_note','sos_webhook_url'].forEach(k => {
    document.getElementById(k).value = c[k] || '';
  });
}
async function saveCfg() {
  const body = {};
  ['contact_name','contact_phone','wearer_note','sos_webhook_url'].forEach(k => {
    body[k] = document.getElementById(k).value;
  });
  await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  document.getElementById('saveMsg').textContent = '已保存！';
  setTimeout(()=>document.getElementById('saveMsg').textContent='', 2000);
}
async function sim(level, category, direction, short_tip) {
  await fetch('/tool/guide_state?source=web', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({level, category, direction, short_tip})});
  refresh();
}
async function simTL(color, can_cross, tip) {
  await fetch('/tool/traffic_light?source=web', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({color, can_cross, tip})});
  refresh();
}
async function simSOS() {
  await fetch('/tool/sos?source=web', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({reason:'控制台演示触发紧急联系卡'})});
  refresh();
}
loadCfg(); refresh(); setInterval(refresh, 1500);
</script>
</body>
</html>
"""


def start_tool_server(store: StateStore) -> Tuple[ThreadingHTTPServer, threading.Thread]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # 保持控制台安静

        def _send_json(self, code: int, data: dict) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > 65536:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                raw = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            elif path == "/api/status":
                self._send_json(200, {"state": store.snapshot(), "events": store.recent_events(25)})
            elif path == "/api/settings":
                self._send_json(200, load_settings())
            elif path == "/health":
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            path, _, query = self.path.partition("?")
            source = "web" if "source=web" in query else "model"
            body = self._read_json()

            if path == "/tool/guide_state":
                rec = store.update_guide_state(
                    level=str(body.get("level", "caution")),
                    category=str(body.get("category", "obstacle")),
                    direction=str(body.get("direction", "straight")),
                    short_tip=str(body.get("short_tip", "")),
                    source=source,
                )
                self._send_json(200, {"ok": True, "displayed": rec["tip"], "level": rec["level"]})

            elif path == "/tool/traffic_light":
                rec = store.set_traffic_light(
                    color=str(body.get("color", "none")),
                    can_cross=bool(body.get("can_cross", False)),
                    tip=str(body.get("tip", "")),
                    source=source,
                )
                self._send_json(
                    200,
                    {"ok": True, "color": rec["color"], "can_cross": rec["can_cross"], "displayed": rec["tip"]},
                )

            elif path == "/tool/sos":
                reason = str(body.get("reason", "用户请求协助"))
                settings = load_settings()
                notified = _send_sos_webhook(reason, settings)
                store.trigger_sos(reason=reason, notified_msg=notified, source=source)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "sos_card": "shown",
                        "contact": settings.get("contact_name", "家人"),
                        "notify_status": notified,
                    },
                )

            elif path == "/tool/mode":
                req_mode = body.get("mode")
                new_mode = store.switch_mode(req_mode if req_mode in MODE_LABELS else None, source=source)
                self._send_json(200, {"ok": True, "mode": new_mode, "label": MODE_LABELS[new_mode]})

            elif path == "/tool/volume":
                new_volume = store.set_volume(body.get("volume"), source=source)
                self._send_json(200, {"ok": True, "output_volume": new_volume})

            elif path == "/api/settings":
                updated = save_settings(body)
                if "output_volume" in body:
                    store.set_volume(updated.get("output_volume"), source="web")
                    updated = load_settings()
                self._send_json(200, {"ok": True, "settings": updated})

            else:
                self._send_json(404, {"error": "unknown tool endpoint"})

    server = ThreadingHTTPServer((TOOL_SERVER_HOST, TOOL_SERVER_PORT), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="tool-server")
    thread.start()
    return server, thread
