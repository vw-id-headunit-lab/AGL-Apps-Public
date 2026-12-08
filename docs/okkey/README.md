# okkey —— 方向盘方控键执行器（逆向说明 + 离线部署）

> 本目录整理的是 ID.3（上汽大众 ICAS3，SW2995）车机上运行的单文件程序 `okkey`：
> 它把方向盘上原厂没有定义的功能键，接到车机 HMI 的本机接口与安卓车机上。
> 这里不是 BetterMEB 插件包：没有 `plugin.json`，也不进 `catalog.tsv`，只作为文档与离线部署脚本存在。

## 它做什么

| 按键 | 默认行为 |
| --- | --- |
| 方向盘 OK | 长触 600ms 播放 / 暂停（CarPlay 或安卓本机，按“谁在出声”自动选） |
| 上一曲 / 下一曲 | 切歌（同上自动选源） |
| MODE 摇杆左 / 右 | 长触 1s 切驾驶模式：左=舒适，右=运动 |
| MODE / 语音键 / 滑条 | 由 `keymap.json` 决定：轻按、双击、长按、滑条 tick、组合序列、场景 |

执行器只读原厂接口，不改原厂映射表、不建 systemd 单元、不碰 `system/` 分区；停掉进程方向盘立即回到原厂行为。

## 组成

| 文件 | 作用 |
| --- | --- |
| `okkey` | 静态 arm64 单文件执行器（Go，无外部依赖） |
| `start.sh` / `stop.sh` / `status.sh` | 启停与状态（幂等，日志 `/tmp/okkey.log`） |
| `watch.sh` | 标定：只记录键状态变化，不注入 |
| `install.sh` / `uninstall.sh` | 写/摘开机钩子，一键回滚 |
| `keymap.json` | 配置（位于 `/data/work/viewmode/keymap.json`，由设置页或手工维护） |

## 数据通路

```text
方向盘 ──► HMI input 服务 (:49611 /input/keyStates/)
                  ▲ 每 60ms 轮询全部方控键（name → uuid → state）
             okkey（Go / arm64 / 单文件）
                  │
      ┌───────────┴────────────┐
      │ CarPlay 虚拟键          │ 安卓车机（adb）
POST /smartphoneintegration/keyEvents/<uuid>      adb shell media dispatch …
{"state":"pressed"} → 70ms → released             └─► adb 包装脚本：媒体动作改投
      │                                                 :49703 /androidcontrol/entertainmentActions/
 spi-service ─► carplay 会话 ─► iPhone
```

细节、证据与状态机见 [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md)。

## 离线部署

1. 把 `okkey` 与 `deploy/*.sh` 放到车机 `/data/work/okkey/`（`scp -O`，旧版 scp 协议）。
2. `sh /data/work/okkey/install.sh`：写开机钩子（`/data/lge/wlan/hook-extra.sh` 的 `exit 0` 之前，先备份、幂等），并立刻拉起进程。
3. `sh /data/work/okkey/status.sh`：确认进程、键映射与日志。
4. 配置：把 `keymap.example.json` 改好放到 `/data/work/viewmode/keymap.json`；执行器按内容变化热加载。

开机链路（实车当前形态）：`hook-extra.sh` → `adb-setup.sh` + `adb connect <安卓车机>:5555` → `boot-arm.sh`（等 `:49670` 驾驶模式接口就绪）→ 挂 viewmode agent → `start-okkey.sh`（带 `-view-cmd` / `-ok-hold 600ms` / `-view-hold 1s`）→ 12 秒后 `touch /tmp/viewmode.armed` 上膛。

## 配置

`keymap.json` 结构（完整示例见 `keymap.example.json`）：

```json
{
  "enabled": true,
  "keys": {
    "ok": {"short": "none", "double": "media.playpause", "hold": "none", "holdms": 700}
  },
  "sequences": {"ll": "none", "lr": "none"},
  "scenes": {"blast": {"label": "撒野", "actions": ["dm.sport", "volume.up"]}}
}
```

- 每个键四格：`short` 轻按、`double` 双击、`hold` 长按、`holdms` 长按阈值；`holdms<=0` 表示按下即触发（滑条 tick 用这一档）。
- `sequences` 是两键组合（`ll/lr/ml/mr/rl/rr`）。
- `scenes` 由 `/data/work/viewmode/trigger` 触发，文件内容为 `<场景id> <时间戳>`，执行 `actions` 数组。
- `feedback` 字段目前只保留，不产生振动/提示音。

## 验证

```sh
/data/work/okkey/okkey -version          # v1.20.0
/data/work/okkey/okkey -status           # 安卓 / CarPlay / 通话态 + 键 UUID 解析
/data/work/okkey/okkey -monitor          # 打印所有方控 mfl* 键变化（标定用）
/data/work/okkey/okkey -selftest         # 只测投递链路，立刻发一次 playPause
sh /data/work/okkey/watch.sh start       # 只记录不注入；show 看结果
tail -f /tmp/okkey.log
```

## 已知限制

- 通话中“OK 键挂断”在 HTTP 层无法实现（CarPlay 通话资源是只读的），默认 `-call-ok=ignore`。
- OK 键同时被原厂交给仪表，按一下仪表仍会翻行驶数据页，Linux 侧没有接口拦。
- 依赖 root（写开机钩子）与 HMI 在线；HMI 重启后需等接口恢复。
- 仅 SW2995 实车验证，3001 未验证。

## 回退

```sh
sh /data/work/okkey/uninstall.sh   # 停进程、摘钩子、删目录
```

不修改原厂文件，卸载后方向盘即恢复原厂行为；CarPlay 与其它方控键不受影响。
