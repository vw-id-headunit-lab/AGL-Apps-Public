# okkey v1.20.0 逆向分析

本文说明 ID.3（ICAS3 / SW2995）上运行的 `okkey` 是如何把方向盘按键接到车机接口的，
所有结论都来自车机上的只读检查（脚本、运行态、二进制字符串与 Go 符号表），不依赖作者口述。

## 1. 分析对象与方法

| 项 | 值 |
| --- | --- |
| 路径 | `/data/work/okkey/okkey` |
| 大小 | 6,357,152 字节 |
| MD5 | `03021a5d6e426393e5d76341b9dbde63` |
| 版本 | `okkey -version` → `okkey v1.20.0` |
| 编译器 | Go 1.27.4（字符串表内 `go1.27.4`） |
| 形态 | Linux arm64 单文件，无外部依赖 |

方法：

1. 只读遍历 `/data/work/okkey` 与开机钩子，确认真实启动参数；
2. `okkey -h` 取完整 flag 集（Go 的 flag 包打印后即退出，不会进主循环）；
3. `strings -a` 提取端点、默认值、状态字面量与日志模板；
4. 从 Go pclntab 提取 `main.*` 函数名（二进制未 strip 函数名），与行为对照；
5. 运行态 `ps` 取实际命令行，`-status` 取当前解析结果，`/tmp/okkey.log` 取心跳与触发记录。

## 2. 系统拓扑

执行器只和本机回环接口打交道，不接管 CAN，也不改原厂 HMI：

| 端口 | 资源 | 用途 |
| --- | --- | --- |
| 49611 | `/input/keyStates/` | 全部方控/虚拟键，含 uuid、name、state |
| 49533 | `/smartphoneintegration/keyEvents/<uuid>` | 向 CarPlay 投 `pressed` / `released` |
| 49533 | `/smartphoneintegration/smartphoneIntegrationSessions/` | 会话类型与 `playbackState` |
| 49530 | `/phone/calls/` | 通话状态 |
| 49670 | `/sds/drivingModeStatus/` | 驾驶模式（开机就绪探针也用它） |
| 49703 | `/androidcontrol/entertainmentActions/` | 安卓媒体动作（adb 包装脚本改投到这里） |
| 49777 | TCP（socat） | viewmode agent 的 DSI 驾驶模式通道 |

## 3. 输入：轮询 keyStates

执行器不做事件订阅，而是**每 60ms**（`-interval`，默认 `60ms`）`GET /input/keyStates/`，一次拿到全部方控键。
返回数组元素形如 `{"keyId":"<uuid>","name":"<name>","state":"<state>"}`；程序按 `-ok-name` / `-next-name` / `-prev-name` / `-fc1-name` / `-fc2-name` 等**候选名列表**（逗号分隔）匹配，同名多实例可用 `-key-ids playPause=<uuid>,skipNext=<uuid>` 固定。

固件里的状态字面量：`noState` → `pressed` → `released`；触摸区另有 `touched`、`pressedNormal`、`longPressNormal1/2/3`。

## 4. 判定：边沿 + 长按档

- `isPress` 认 `pressed / pressedNormal / longPressNormal*`；`isRealPress` 额外排除 `touched`（VIEW 可用 `-view-press-only=false` 放开）。
- 只在**按下沿**记录时间；到达 `holdms`（keymap 每键配置）才算长按，触发一次后标记，后续状态升到长按档**不再当作松手**去执行短按动作。
- 短按 = 在 `holdms` 之前松手；双击 = 两次短按落在双击窗口内；同类动作最小间隔 `-min-gap`（默认 400ms）防连击。
- 组合序列：`ll / lr / ml / mr / rl / rr`（左/中/右 两键相邻按下）。
- “上膛”：`start-okkey.sh` 启动 12 秒后才 `touch /tmp/viewmode.armed`；驾驶模式脚本在没有该文件时直接拒绝，避免开机瞬间的残留触摸态被当成按键。

## 5. 输出：两条通道

**CarPlay**：`playPause / skipNext / skipPrevious` 本身也是 keyStates 里的虚拟键，程序解析出它们的 uuid，然后
`POST /smartphoneintegration/keyEvents/<uuid>`，body `{"state":"pressed"}`，保持 `-hold`（默认 70ms）后再发 `{"state":"released"}`。spi-service 把这对事件转成 CarPlay 会话的媒体键，经链路送到 iPhone。

**安卓本机**：`adb shell media dispatch play-pause|next|previous`。实车上 adb 被包装成 `okkey-adbwrap2.sh`：把这三类 `media dispatch` 直接改投 `http://127.0.0.1:49703/androidcontrol/entertainmentActions/`（`{"type":"playPause"}` 等），其余命令透传，并在设备掉线时做一次 `disconnect` + `connect` 自愈。

**选源**：`chooseSource` 读 CarPlay 会话（`active` / `playbackState`）与安卓播放态，谁在出声控谁；`-force-car-skip` 可强制由本程序注入上一曲/下一曲（默认交给原厂转发，避免翻两首）。

## 6. 通话

`callInfo` 同时读 `/phone/calls/` 与 `smartphoneintegration` 的 calls 资源。默认 `-call-ok=ignore`：通话中按 OK 不做任何事。`-call-ok=hangup` 是实验项——HTTP 层只能“请求”，CarPlay 通话的挂断实际走私有 DSI/BAP，实测不生效。

## 7. 驾驶模式 / VIEW 摇杆

`-view-cmd "/data/work/drivemode.sh side {side}"`：按左/右把 `{side}` 替换成 `left` / `right` 执行。脚本先 `curl :49670` 读当前模式，再用 `socat` 连 `127.0.0.1:49777` 让 viewmode agent 调原厂 DSI 的 Charisma profile：左=舒适(1)，右=运动(3)。脚本自带 3 秒去抖与 armed 检查。

## 8. keymap 协议

配置文件 `/data/work/viewmode/keymap.json`，由原生设置页或手工写入：

| 字段 | 含义 |
| --- | --- |
| `enabled` | 总开关 |
| `feedback` | 预留（当前只有字段，无振动/提示音） |
| `keys.<key>.short` | 轻按动作 |
| `keys.<key>.double` | 双击动作 |
| `keys.<key>.hold` | 长按动作 |
| `keys.<key>.holdms` | 长按阈值；`<=0` 表示按下即触发（滑条 tick 用） |
| `sequences.ll/lr/ml/mr/rl/rr` | 两键组合动作 |
| `scenes.<id>.label/actions` | 场景名与动作序列 |

动作清单：`media.playpause` `media.next` `media.prev`、`ac.on` `ac.off`、
`dm.eco` `dm.comfort` `dm.sport` `dm.custom`、`volume.up` `volume.down`、`nav.home` `nav.stop`、`none`。
空调与导航走插件 agent 的本地桥（默认 `127.0.0.1:49790`，端口实际值在 `/data/work/wk-bridge.port`）；`nav.home` 优先原厂导航桥，失败再回退高德 `bydautomap://` 意图。

**热加载**：程序按文件**内容**比对（不是只看 mtime）。设置页每 2 秒重写一次文件时，内容不变就不重建按键状态，避免把按住计时清零导致长按永远轮不到。

## 9. 场景触发

`/data/work/viewmode/trigger` 内容为 `<场景id> <时间戳>`；`checkSceneTrigger` 发现变化后按 `scenes[id].actions` 顺序执行（如 `blast` → `dm.sport` + `volume.up`）。

## 10. 启动与自愈

```text
/data/lge/wlan/hook-extra.sh
  └─ sleep 18 → adb-setup.sh + adb connect <安卓车机>:5555 → sleep 6 → boot-arm.sh
       ├─ 轮询 :49670 直到驾驶模式接口就绪
       ├─ attach.sh（挂 viewmode agent）
       ├─ start-okkey.sh（带 -view-cmd / -ok-hold 600ms / -view-hold 1s）
       └─ start-wheelkeys.sh
```

`start.sh` 幂等（`pgrep` 排除 `-watch` 实例）、日志超过 256KB 轮转、`nohup setsid` 脱离终端、写 `/tmp/okkey.pid`；`stop.sh` 先 TERM、20×0.1s 后 KILL。异常只记日志不退出。

## 11. 二进制侧证据

| 证据 | 内容 |
| --- | --- |
| 端点字符串 | `http://[::1]:49611/input/keyStates/`、`http://[::1]:49533/smartphoneintegration/keyEvents/`、`…/smartphoneIntegrationSessions/`、`http://[::1]:49530/phone/calls/`、`http://127.0.0.1:49790` |
| 配置路径 | `/data/work/viewmode/keymap.json`、`/data/work/viewmode/trigger`、`/data/work/wk-nav.txt`、`/data/work/carnet/adb`、`/data/work/carnet/lib` |
| 函数符号 | `main.readKeys` `main.keySnap` `main.resolveKeyURL` `main.ensureKey` `main.isPress` `main.isRealPress` `main.handleShort` `main.dispatchAction` `main.chooseSource` `main.carplayInfo` `main.androidPlayback` `main.adbMedia` `main.callInfo` `main.runDrivemode` `main.kmFile.binding` `main.activeKeymap` `main.runScene` `main.checkSceneTrigger` `main.printStatus` |
| 默认参数 | `-interval 60ms`、`-hold 70ms`、`-long 900ms`、`-min-gap 400ms`、`-ok-hold 0`、`-view-hold 0`、`-view-press-only true` |
| 运行态 | `ps` 显示实车以 `-ok-hold 600ms -view-hold 1s -view-cmd /data/work/drivemode.sh side {side}` 启动；`-status` 打印 `key playPause -> …/keyEvents/<uuid>`、`key skipNext -> …/<uuid>` |

## 12. 可复现构建

```sh
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build \
  -trimpath -buildvcs=false -ldflags "-s -w" -o okkey .
```

## 13. 限制与风险

- 只走本机回环 HTTP，接口无鉴权、无签名；任何本机进程都能投同样的事件，只适合在已 root 的车机上自用。
- 通话挂断做不到（见第 6 节）；OK 键的仪表翻页拦不住（原厂同时把该键给了仪表）。
- 依赖 root 与 HMI 在线；HMI 重启后要等 `:49611` 恢复。
- 仅 SW2995 实车验证，3001 的端点与几何未验证。
- 停/卸不改原厂文件；`uninstall.sh` 只摘自己写进 `hook-extra.sh` 的那一行。
