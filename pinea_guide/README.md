# 🐾 松果汪 · 盲人智能导盲小助手 (PineaGuide)

基于 **松果CAM（MaixCAM2）** 与 **OpenBMB MiniCPM-o 5 / CPM Harness** 打造的胸挂式实时盲人出行辅助硬件应用。

挂在视障人士胸前时，摄像头持续识别前方人行道、占道车辆、施工围挡、低矮树枝、台阶落差与红绿灯变化，通过全双工语音即时播报行进指引与危险提醒，并随时回答「前面是什么」「能过马路吗」等提问；胸前 2.4 寸屏幕则化身一只超可爱的卡通小导盲犬 **「松果汪」**，用直观的卡通表情、绕行箭头、红绿灯挂件和一键大字紧急联系卡，向路人与家属传递清晰信号。

## 使用的模型与硬件

| 维度 | 说明 |
|---|---|
| 硬件平台 | 松果CAM（Sipeed MaixCAM2，AX630C + 8MP 摄像头 + 2.4" 640×480 触摸屏 + 双麦 + 扬声器 / 蓝牙耳机） |
| 核心模型 | **MiniCPM-o 5 (`minicpm-o5-realtime`)** —— 通过 MAP 平台实时全模态协议 v5 提供实时视觉理解、全双工语音对话、随时打断与 Function Call |
| 运行框架 | **CPM Harness (`o5-harness-rs --headless`)** + 自定义 HTTP 工具服务 (`127.0.0.1:8765`) + 独立卡通 UI 渲染引擎 |

## 模型如何驱动硬件行动（闭环设计）

模型不仅输出语音，还通过 CPM Harness 的 **Custom HTTP Tools (Function Call)** 实时控制设备屏幕、提示状态与家属通知：

1. `update_guide_state`：识别到占道车辆、台阶、围挡、树枝或路况畅通时，驱动屏幕即时切换卡通表情（开心巡航 / 安全帽注意 / 红牌 STOP 危险）、大号绕行方向箭头与底部字幕气泡，并写入结构化出行日志。
2. `set_traffic_light`：识别红绿灯变化或用户询问「能过马路吗」时，驱动屏幕卡通红绿灯挂件实时亮灯与停/行指引。
3. `trigger_sos`：用户语音求助（「联系家人」「打开紧急联系卡」）时，立刻全屏切换为大字高对比度**紧急联系卡**方便路人协助，并支持通过 Webhook（飞书 / 钉钉 / 企业微信）推送紧急提醒给家属。
4. `switch_nav_mode`：语音或触摸一键切换「巡航导盲 / 过马路模式 / 室内走廊」。

## 设置界面（声音 / 蓝牙耳机）

![声音设置界面](screenshots/settings_sound.png)

主界面右上角「**设置**」进入设置页，顶部两个大标签可切换「声音」与「蓝牙耳机」：

- 大字显示当前音量（0% 时显示「静音」），并有卡通音量条；
- 「**－ 小声**」「**＋ 大声**」两个超大按钮，每次调节 10%，范围 0%～100%；
- 「**完成，返回导盲**」返回主界面；
- 音量保存到板端 `user_settings.json`（重启应用后仍然保留）。停止点按约 0.8 秒后会自动按新音量重启一次 O5 Harness（会短暂重新连接，画面与摄像头不受影响）。

调试时也可直接调用本地接口：`POST http://<板子IP>:8765/tool/volume?source=web`，JSON 为 `{"volume": 40}`。

> 外放回声明显时建议使用较低音量（默认 30）或改用耳机；O5 官方配置也建议在回声明显时调低 `audio.outputVolume`。

### 蓝牙耳机页

![蓝牙耳机设备列表](screenshots/settings_bluetooth_devices.png)

- 进入「蓝牙耳机」页不自动扫描，需点「**扫描设备**」主动搜索（扫描约 4 秒自动停止）；静止/已配对/音频类候选优先，最多显示 4 个。
- 让耳机进入配对模式后，点列表里的设备名称即可自动配对、信任并连接（后台用 BlueZ `bluetoothctl --agent NoInputNoOutput`，适用于常见的无密码 Just Works 耳机，不阻塞界面）。
- 连接成功的设备整行变绿，状态栏显示「已连接：设备名」；点「**断开连接**」可断开。运行日志在 `bluetooth.log`（已 gitignore）。
- 扫描中/连接中状态胶囊会脉冲，页面其余操作会暂时忽略，完成后自动恢复。

> ⚠️ 当前板端只有基础 BlueZ 5.64，没有 PulseAudio / PipeWire / BlueALSA，也没有 A2DP 音频传输路由。这个界面能完成**蓝牙搜索、配对、连接、断开**；但配对成功不等于系统播放会自动切到耳机。要让 O5/松果汪的语音从蓝牙耳机出声，还需安装并配置蓝牙音频栈，并让 O5 的输出走该音频设备；不要在没做这一步前期待耳机有声音。

> 🐞 **板载蓝牙会整机重启的已知问题**：松果CAM 的 WiFi+蓝牙组合芯片（AICWF，驱动 `aic_btsdio`）在内核 4.19 下存在 BLE 后台扫描的 use-after-free（`bg_scan_update → __hci_update_background_scan → kfree`，内核 `Kernel panic - not syncing: Fatal exception`）；`bluetoothd` 启动即报 `reset Adv Monitors: Unknown Command (0x01)`。反复 `bluetoothctl scan on`（尤其纯电池 `Discharging` 供电时）会高频触发它，导致几分钟内整机掉电重启。**规避办法**：把 `/etc/bluetooth/main.conf` 里 `ControllerMode` 设为 `bredr`（关闭 BLE，重启 `bluetooth.service`）。经典蓝牙耳机（A2DP/HFP）走 BR/EDR 不需要 BLE，配对/连接不受影响；若以后需要 BLE（如手机 App 直连），改回 `dual` 即可（原始配置已备份为 `main.conf.bak.*`）。

### 摄像头起不来的两个坑（已修复，含排查过程）

症状：`open ax_isp fail: No such file or directory` / `RuntimeError: vi init failed`，或分辨率一超过 320×240 就在 `VI::add_channel` 段错误。

**坑 1：开机加载 `ax_vpp.ko` 偶发失败，ISP 驱动级联挂掉**

```
insmod: ERROR: could not insert module /soc/ko/ax_vpp.ko: Invalid module format
insmod: ERROR: could not insert module /soc/ko/ax_gdc.ko: Unknown symbol in module
insmod: ERROR: could not insert module /soc/ko/ax_proton.ko: Unknown symbol in module   ← ISP/VIN 核心
```

`ax_proton` 加载失败就没有 `/dev/ax_proton`，摄像头彻底打不开。驱动由 `/etc/rc.local` → `/soc/scripts/auto_load_all_drv.sh` 加载，模块文件本身没坏（`modinfo` 的 vermagic 与内核 4.19.125 一致，事后手工 `insmod` 能成功），属于开机瞬间读文件/供电不稳导致的偶发失败。
修复：[`tools/fix_ax_drivers.sh`](tools/fix_ax_drivers.sh) + 开机服务 `axdrv-retry.service`，在 rc.local 之后按 `ax_vpp → ax_gdc → ax_proton → ax_mipi_switch → ax_avs` 顺序补齐并重试，日志写到 `/var/log/axdrv_retry.log`。

**坑 2：运行时库链接指向旧库，导致高分辨率必崩**

`/maixapp/maixcam_lib.version` 记录运行时是 **1.2.5**，但 `/usr/lib/libmaixcam_lib.so` 却被指到了旧库 `libmaixcam_lib_bak.so`（2026-11-21）。旧库在当前内核下只有 320×240 能开，其它分辨率（连 160×120）全部在 `maix::middleware::maixcam2::VI::add_channel` SIGSEGV（gdb 栈定位；官方自带 `feeder_camera.py` 同样崩，与松果汪代码无关）。切到 `libmaixcam_lib.so.1.2.5` 后 512×384 / 640×480 立刻正常。

> ⚠️ 关键坑：`libmaixcam_lib_bak.so` 与 `libmaixcam_lib.so.1.2.5` 的 **SONAME 相同**，只要 `_bak` 还在 `/usr/lib`，任何 `ldconfig`（装包、开机都会跑）都会把符号链接改回 `_bak`——这也是最初误判"换库无效"的原因。必须把 `_bak` 移出 ld 搜索路径。

修复：[`tools/fix_camera_runtime.sh`](tools/fix_camera_runtime.sh)，把旧库移到 `/root/maix_lib_backup/`，链接指向 `libmaixcam_lib.so.1.2.5` 后 `ldconfig`，并做一次 512×384 出帧自检。

摄像头分辨率保持出厂的 **512×384@15**（送 O5）+ 640×480 预览；传感器为 OS04D10（原生 2560×1440@30）。

## 主动巡检（场景变化 → 云端确认 → 自动提示）

O5 Harness 的 Rust 内核不开放源码，因此这里没有复制其二进制，而是查看其行为并用板端官方签名代码直接调用 MAP 的模型 API：

- 摄像头喂流进程除了给 O5 送原始帧外，还把 152×114 缩略图（约 7 FPS）和一张 512×384 JPEG 快照（约 2 FPS）原子写到 `/dev/shm`；主动巡检不再重复打开摄像头。
- `proactive.py` 的 `SceneWatcher` 读取缩略帧，做「4 倍下采样亮度 + 扣除整帧均值后的平均绝对差」，静止时约 0.0～0.5，转动/走动/画面被挡时可达 20～50+。默认阈值 `18`、冷却 `10s`，可在环境变量 `PINEA_PROACTIVE_DIFF`、`PINEA_PROACTIVE_COOLDOWN` 中调整；`PINEA_PROACTIVE_DEBUG=1` 会在 `proactive.log` 记录分数。
- 触发后取最新 JPEG，只读复用预装的 `map_demos` 签名工具和扫码绑定的设备凭证（**不存任何 Key**）直接调用 **MiniCPM-V-4.7-1B**（`POST /v1/chat/completions`），要求返回 JSON：`scene / alert / level / category / direction / short_tip / speech`。
- 模型确认有风险、或 `scene` 与上次不同（例如 indoor → outdoor / street / stairs）时，调用 `update_guide_state(source="proactive")` 更新松果汪表情、方向箭头、字幕和出行日志；随后调用 **VoxCPM2**（`POST /v1/audio/speech`）合成短句，经 `aplay -D plughw:0,1` 播报。O5 正在说话时最多等 4 秒，避免抢话。
- 小模型若识别出室外/台阶但漏填 `alert/speech`，会用固定模板补一句（如「已到室外，请留意脚下台阶和来往车辆」）；画面亮度低于 6（镜头被遮挡）则本地直接提示「镜头被遮挡，请检查胸前设备」。

这条主动巡检链路与 O5 实时会话是**两条独立通道**：O5 继续负责实时听/说/看和 4 个工具；场景变化巡检是额外的低频补充请求（每次约 0.7～1.5s、约 760 tokens，受绑定账号额度约束）。它不会也不能向 O5 的 WebSocket 注入用户消息；如需完全由 O5 主动开口，需要使用官方 realtime SDK 自行维护会话，而当前 Harness 的 Rust 二进制未暴露该入口。

> 待供电稳定后继续做长时间真机验证：当前开发板在纯电池（`Discharging`）下多次出现整板重启，导致主动提示的「场景变化 → 语音外放」闭环只完成了分段验证（本地差分触发、签名视觉 API、VoxCPM 合成 + aplay 播放均已单独跑通）。

## 部署与运行

1. 确保松果CAM 已联网、在 MAP 平台扫码绑定，且套件已 OTA 至含 `o5-harness-rs` 的版本（`1.1.12+`）。
2. 将本项目部署至板端 `/maixapp/apps/pinea_guide/`，刷新桌面应用索引：
   ```bash
   python3 /maixapp/apps/gen_app_info.py
   ```
3. 在板子首页点击 **「松果汪导盲」** 即可启动；按实体 `Func` 键或点击屏幕右上角「退出」返回首页。
4. 同局域网电脑/手机浏览器访问 `http://<板子IP>:8765/`，可查看实时出行预警日志并配置紧急联系人姓名、电话与家属推送 Webhook（也可通过环境变量 `PINEA_SOS_WEBHOOK` 传入，仓库不含任何 Key 或真实隐私信息）。

### 让 O5 的语音走蓝牙耳机（aplay 路由拦截）

O5 Harness 的二进制里把播放设备**硬编码**成板载声卡：

```
aplay -q -D plughw:0,1 -r -f S16_LE -c1      # 语音播放
arecord ... plughw:CARD=Audio,DEV=0           # 麦克风采集
```

配置项与 `--help` 都没有"输出设备"可选，所以**蓝牙耳机连上了也不会有声音**——链路是通的，但声音仍然从板载扬声器出来。

解决办法：在 `aplay` 这一层拦截。[tools/aplay-bt-route.sh](tools/aplay-bt-route.sh) 安装到 `/usr/local/bin/aplay`（PATH 中优先于 `/usr/bin/aplay`），行为是：

- 检测到已连接的 **A2DP** 设备（`bluealsa-aplay -L`）→ 把 `-D plughw:0,1` 换成 `bluealsa:SRV=org.bluealsa,DEV=<MAC>,PROFILE=a2dp`
- 没有蓝牙或蓝牙播放失败 → 自动回退板载扬声器（`/var/log/aplay-route.log` 有记录）
- 其它 `aplay` 用法完全透传

```bash
install -m 755 tools/aplay-bt-route.sh /usr/local/bin/aplay
```

额外好处：声音走耳机后，房间里不再有外放回声，麦克风也就不会把自己的播报当成"用户插话"，**从物理上消除自我打断**。

### 为什么"连上耳机却没声音"，以及最终解法（LD_PRELOAD 拦截 snd_pcm_open）

`aplay` 包装脚本只覆盖了 shell 调用路径；实测 O5 的语音播放**不是走 aplay**，而是直接调用 ALSA 库打开 `plughw:0,1`（日志 `hwref: playback plughw:0,1 buffer=2880 period=480`）。所以必须在 libasound 这一层拦截。

方案三件套：

1. **`tools/bt_pcm_route.c`** → 编译成 `/usr/local/lib/libbtpcm.so`
   拦截 `snd_pcm_open`：当设备名是 `plughw:0,1`/`hw:0,1` 且 `/dev/shm/pinea_guide_bt_sink` 存在时，换成 `pinea_bt`；蓝牙打开失败会自动回退板载，不会把声音弄丢。
2. **`BluetoothManager._apply_audio_route()`**
   蓝牙 A2DP 真连上时自动生成 `/etc/asound.conf` 里的 `pcm.pinea_bt`（`type plug` → `bluealsa` A2DP，`rate 48000`/`channels 2`，解决 O5 的 24k 单声道与 A2DP 48k 立体声不匹配），并写 `/dev/shm/pinea_guide_bt_sink`；断开时删除。
3. **`HarnessBridge.start()`** 给 O5 进程加 `LD_PRELOAD`；**`main.py`** 检测 `bt_connected_mac` 变化后自动重启 O5——因为 O5 只在启动时打开一次播放设备。

编译与部署：

```bash
gcc -O2 -shared -fPIC -o /usr/local/lib/libbtpcm.so tools/bt_pcm_route.c -ldl
```

实测（用 O5 完全相同的参数）：`LD_PRELOAD=... aplay -D plughw:0,1 -r 24000 -f S16_LE -c 1 x.wav` 返回 0，且 O5 进程不再持有板载扬声器 `pcmC0D1p` 的 fd。
