# 模型 API

基础地址 `https://api.modelbest.cn`，兼容 OpenAI 规范，请求头 `Authorization: Bearer <API Key>`。完整接口见 [MAP 平台文档](https://platform.modelbest.cn/console/docs/)。

**Key**：在 MAP 平台控制台 →「API Keys」创建个人 API Key。扫码绑定得到的设备凭证由预装应用和 O5 Harness 使用，需要请求签名，自己写的程序请用个人 API Key。

## 模型

以 `GET /v1/models` 返回为准。

| 模型 ID | 接口 | 能力 |
|---|---|---|
| `MiniCPM-V-4.7-1B` / `MiniCPM-V-4.7-35B-A3B` | `POST /v1/chat/completions` | 图像、视频理解 |
| `MiniCPM-OCR-1.0` | `POST /v1/chat/completions` | 文档解析 |
| `VoxCPM2` | `POST /v1/audio/speech` | 语音生成、音色克隆 |
| `minicpm-o5-realtime` | `WSS /v1/realtime` | MiniCPM-o 5（内测，参赛者已开通）：实时全模态 + 思考 + Function Call |
| `MiniCPM-o-4.5-Realtime` | `WSS /v1/realtime` | 实时语音 / 视频对话 |
| `MiniCPM5-1B` / `MiniCPM5-2B` | `POST /v1/chat/completions` | 文本 |

## 容易出错的地方

- **图片**：用 `data:image/jpeg;base64,...` 内嵌。MaixPy 取 JPEG：`img.to_jpeg(90).to_bytes()`。
- **语音生成**：返回 SSE 分片（`speech.audio.delta` … `speech.audio.done`），不是完整文件；声音描述写在文本前的括号里，如 `(温柔)你好`；克隆用 `ref_audio` / `ref_text`。
- **实时对话（o5）**：
  - 地址 `wss://api.modelbest.cn/v1/realtime?model=minicpm-o5-realtime&mode=audio`（`video` 为带画面），连接后不能切换 mode；
  - 先等 `session.queue_done`，再发 `session.init`；FC 双工需 `fc_duplex: true` + `protocol_version: "5"`；
  - 每秒发一个 Unit（16 kHz float32 PCM），没说话也要发静音；`video` 模式每个 Unit 恰好一帧；
  - 工具由调用方执行，结果用 `input.tool_result` 回传；
  - 协议细节见 [MiniCPM-o 5 实时协议](https://platform.modelbest.cn/console/docs/api/realtime-o5)。
- **实时对话的回声**：扬声器和麦克风在同一外壳里，模型会听到自己。做实时对话类作品优先用 [CPM Harness](03-CPM-Harness.md)，它已处理回声消除和打断。
