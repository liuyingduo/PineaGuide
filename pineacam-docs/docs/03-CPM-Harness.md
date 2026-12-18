# CPM Harness

板上运行的智能体，专为 MiniCPM-o 5 打造：前台 o5 实时看、听、说，开启后台模型后，遇到多步任务可通过 Function Call 委派给后台，后台调用工具后交回前台口播。通过 OTA 安装，接替首页原来的 MiniCPM-o 入口，显示为 **O5 Harness**。

```text
              +-------------------------+
              |  Natural-language task  |
              +------------+------------+
                           |
                           v
+------------ CPM Harness (on PineaCam) -------------+
|                                                    |
|  Foreground: MiniCPM-o 5  (see / hear / speak)     |
|       |  multi-step task                           |
|       v                                            |
|  Background model --> tools --> result --> speak   |
|                                                    |
|  Memory (SQLite)        Echo cancellation          |
+--------------------------+-------------------------+
                           |
        +--------+---------+---------+----------+
        v        v         v         v          v
     Camera   Mic/Spk   Screen   Model API   Network
```

## 凭证

在任一预装应用里扫码绑定过（见 [上手](01-上手.md#绑定)），打开 Harness 点「开始」即可，不用填 Key。

也可以用自己的 MAP 个人 API Key：写进 `/root/o5_config.json` 的 `foreground.apiKey`，非空时优先使用。

## 配置

| 位置 | |
|---|---|
| 程序与日志 | `/maixapp/modelbest/current/apps/map_omni_cam2/`（随 OTA 更新），日志 `o5_harness_rs.log` |
| 默认配置 | 同目录 `config.example.json`：已指向 MAP 的 `minicpm-o5-realtime`、协议 v5 |
| 你的配置 | `/root/o5_config.json`，存在时取代默认配置，OTA 不覆盖 |

- 要改配置，先把 `config.example.json` 复制成 `/root/o5_config.json` 再改，不要只写几个字段。
- 改之前先在首页退出 Harness，否则退出时会写回旧设置。
- 前台只支持 MiniCPM-o 5；`foreground.protocolVersion` 保持 `"5"`，`foreground.omniMode` 保持 `"video"`。

| 字段 | 说明 |
|---|---|
| `foreground.mode` | `audio` 纯语音，`omni` 带画面 |
| `foreground.voice` | 内置 `ref_minicpm_signature_fix`、`en-female`、`en-male`、`zh-female-bright`、`zh-female-calm`、`zh-male-deep`、`zh-male-young`，写作 `builtin:<名字>`；也可填板上 WAV 路径 |
| `foreground.taskPrompt` | 人设与任务说明 |
| `foreground.autoStartSession` | 进入应用后自动开始 |
| `background.*` | 后台模型，见下节 |
| `tools.tavilyApiKey` / `serperApiKey` / `braveApiKey` | 网页搜索（可选，没有时尝试免费通道） |
| `tools.amapApiKey` | 高德 Web 服务 Key，开启地图工具 |
| `foregroundMemory.enabled` / `database` / `prewarm` / `switchTokens` | 前台记忆：对话写入板上 SQLite，跨会话检索；上下文满时预热新会话无缝交接 |
| `audio.outputVolume` | 0–100，回声明显时调低 |
| `log.level` | `debug` / `info` / `warn` / `error` |

需要改配置时，直接告诉你的 AI 想要什么，例如「把 O5 Harness 的人设改成 xxx」「给它开启后台委派，用 xxx 模型」「接一个控制舵机的工具」。Key 先放进电脑的环境变量，不要贴进对话。

## 后台模型（可选）

默认关闭。关闭时前台没有 `delegate_task`，不能把多步任务交出去。开启：

```json
"background": {
  "enabled": true,
  "endpoint": "https://<OpenAI 兼容服务>/v1",
  "apiKey": "<该服务的 Key>",
  "model": "<模型 ID>",
  "timeoutSeconds": 60,
  "maxConcurrent": 1,
  "systemPrompt": "返回可以直接口播的简短结论。"
}
```

- 需要 `enabled` 为 true 且 `endpoint` 非空；模型需支持 Function Call，否则只能单轮回答。
- 后台是另一个服务、另一个 Key，扫码绑定不覆盖它；可用 MAP 个人 Key + 文本模型，也可用其他服务商。
- 后台只收到前台交来的那一条任务，看不到对话历史，所以要在 `taskPrompt` 里要求前台把任务说完整。
- 一次委派最长约 `timeoutSeconds` + 65 秒；失败信息会被前台念出来。
- 后台工具：`get_current_time`、`web_search`、`read_web`、`calculate`、`map_search`（需高德 Key），以及 `background: true` 的自定义工具。前台开启记忆后可用 `retrieve_memory`，记忆摘要也会用后台模型。

## 运行

- 桌面：首页点 O5 Harness →「开始」。说「请只回答松果两个字」验证；日志出现 `session.created` 即连上。
- 无界面：在程序目录执行 `./o5-harness-rs --headless`；`--selftest` 为硬件自检。
- 同一时间只能运行一个 Harness 实例。
- `401`：Key 无效或没有 o5 权限；「未绑定 MAP」：先扫码绑定或填 Key。

## 在 Harness 上开发：自定义工具

Harness 本身是成品（不开放源码，无头模式也只是不带界面的同一个程序）。你的代码通过**工具**接入：在配置的 `tools.custom` 里声明，o5 前台和后台模型都能直接调用。

- **HTTP 工具**：Harness 把模型生成的参数以 JSON POST 到你的 URL，响应正文回填给模型。控制舵机、读传感器、触发灯光，就在板上起一个本地服务（如 `http://127.0.0.1:8000/servo`），在里面用 MaixPy 操作外设。
- **MCP 工具**：接入 Streamable HTTP 的 MCP 服务（如 Home Assistant），启动时自动发现工具，模型里的名字是 `mcp_<服务名>_<工具名>`。

```json
{
  "tools": {
    "custom": {
      "http": [{
        "name": "set_servo",
        "description": "把舵机转到指定角度",
        "url": "http://127.0.0.1:8000/servo",
        "parameters": {
          "type": "object",
          "properties": {"angle": {"type": "integer", "minimum": 0, "maximum": 180}},
          "required": ["angle"]
        },
        "foreground": true,
        "background": false
      }],
      "mcp": [{
        "name": "homeassistant",
        "endpoint": "http://<地址>:8123/mcp",
        "headers": {"Authorization": "Bearer <token>"},
        "tools": ["get_state"]
      }]
    }
  }
}
```

| 字段 | 说明 |
|---|---|
| `name` | 1–64 位字母、数字、`_`、`-`；与内置工具重名时内置优先 |
| `parameters` | 对象类型的 JSON Schema |
| `foreground` / `background` | 是否给前台 o5 / 后台模型使用，默认都为 true；需要即时响应的动作放前台 |
| `headers` | 认证头，按字面值发送 |
| `timeoutSeconds` / `maxResultChars` | HTTP 超时（默认 15 秒）/ 返回正文上限（默认 4000 字符） |
| `mcp[].tools` | 导入的原始工具名；省略为全部，空数组为全部关闭 |

最多 64 个自定义工具。改完配置重启 Harness 生效，启动日志会列出被跳过的工具；MCP 只支持 Streamable HTTP。其他定制：`taskPrompt` / `systemPrompt` 改人设与任务，`foreground.voice` 换音色。

## 备用：PicoClaw

CPM Harness 用不了时（例如没有 o5 权限、只需要文本智能体），可以在板上跑 [PicoClaw](https://github.com/sipeed/picoclaw)：Sipeed 的 Go 版轻量智能体，单个静态程序，原生 Function Call，支持 MCP、定时任务、Markdown 记忆。

我们在模拟松果CAM 的环境（330 MB 可用内存、约一颗 A53）里对比过五个开源 claw：

| | PicoClaw | ZeroClaw | NullClaw | nanobot | OpenClaw |
|---|---|---|---|---|---|
| 能力得分（84 题） | 83 | 71 / 82（原生工具调用） | 51 | 83 | 起不来 |
| 常驻内存 | 约 31 MB | 45 MB | 13 MB | 190 MB | 约 1 GB |
| 启动 | 1.2 秒 | 1.3 秒 | 即时 | 70 秒 | 4–6 分钟 |

数据来自模拟环境，未在真板复测。

```bash
# 板上：下载 linux arm64 版（https://github.com/sipeed/picoclaw/releases）后
picoclaw onboard          # 生成 ~/.picoclaw/config.json
picoclaw agent -m "现在几点"
picoclaw gateway          # 常驻；看图、摄像头事件只在网关模式可用
```

模型在 `config.json` 的 `model_list` 里配置，任意支持 Function Call 的 OpenAI 兼容服务都可以（写法 `openai/<模型 ID>` + `api_base`）。

和 CPM Harness 的区别：PicoClaw 是文本智能体，**没有实时语音对话**；自带的 `maixcam` 通道只接收「检测到人」这类事件。官方 README 提示 v1.0 前仍有未解决的安全问题。

