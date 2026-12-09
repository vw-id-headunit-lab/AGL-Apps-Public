# 方向盘自定义按键（wheel-keys）0.5.1

BetterMEB 受管进程插件：把方向盘上原厂没有定义的功能键（长按 / 双击 / 连按序列 / 一键场景）接到车机本机接口，
不接管 CAN、不改原厂映射表、不建开机钩子。停掉插件，方向盘立刻回到原厂行为。

目标环境：SW2995 / ARM64 AGL / 原厂 Java 8（本版本不加载任何 Java 组件）。

## 数据通路

```text
方向盘 ──► HMI input 服务 (:49611 /input/keyStates/)
                 ▲ 每 60ms 轮询全部方控键（name → advancedState）
            wheel-keys 插件（受管进程）
                 │  ├─ 手势状态机（按下 / 长按 / 轻触 / 双击 / 序列 / 和弦 / 场景）
                 │  └─ 动作层（媒体 / 音量 / 驾驶模式 / 空调 / 导航）
                 ▼
   媒体：:49533 /smartphoneintegration/keyEvents/ → 失败回落 VIWI :49611 → adb keyevent
   音量 / 导航：车机 adb（/data/work/carnet/adb，需 LD_LIBRARY_PATH=/data/work/carnet/lib）
   驾驶模式：/data/work/drivemode.sh <mode>
   空调 / 导航桥：127.0.0.1:<port>（端口读 /data/work/wk-bridge.port，缺省 49789）
```

## 目录

```text
manifest.json        BetterMEB 进程生命周期
config.json          出厂默认键位（首次启动复制到 data/keymap.json）
engine.args          原生键名标定参数（首次启动复制到 data/engine.args）
run.sh               exec manager/manager.sh serve
cleanup.sh           exec manager/manager.sh cleanup
manager/manager.sh   单实例锁 / 拉起引擎 / 写 ready / 回收引擎 / 写 cleanup.status
source/okkey/        键位引擎源码（Go，MIT，详见 LICENSE-okkey）
build.py             构建（静态 ARM64 引擎 + 确定性 tar.gz）
verify_package.py    运行包校验（条目、权限、ELF、摘要）
tests/               结构与构建回归（stdlib only）
```

## 安装

BetterMEB Web 本地上传 `wheel-keys-0.5.1.tar.gz`，手动启动；**完成菜单与按键验收后再开自启**。
插件不改默认启动，不碰 `system/vendor/boot`。

前置条件：车机已 root（可读写 `/data`）；`/data/work/carnet/adb` 存在时音量与部分媒体动作才可用，缺失时媒体动作仍可走车机本机 HTTP。

## 配置

配置在插件数据目录下的 `keymap.json`（首次启动由 `config.json` 初始化），按文件**内容摘要**热加载（每 2 秒检一次，内容未变不重建状态，不会把按住计时清零）。

```json
{
  "enabled": true,
  "keys": {
    "viewleft":  { "hold": "dm.comfort", "holdms": 1000, "double": "none", "short": "none" }
  },
  "sequences": { "ll": "dm.eco", "rr": "dm.custom" },
  "scenes": { "blast": { "label": "撒野", "actions": ["dm.sport", "volume.up"] } }
}
```

- 每个键四格：`hold` 长按、`holdms` 长按阈值（`0` = 按下即触发）、`double` 双击、`short` 轻触。
- 可用动作：`none` / `dm.comfort` `dm.sport` `dm.eco` `dm.custom` /
  `media.playpause` `media.prev` `media.next` / `volume.up` `volume.down` /
  `ac.on` `ac.off` / `nav.home` `nav.stop` / `scene.<id>` / `exec:<shell>`。
- 判定口径：双击窗口 380 ms，序列窗口 900 ms，和弦窗口 460 ms，长按下限 200 ms，场景内步骤间隔 400 ms。
- `enabled=false` 时只轮询不动作，等于临时停用而不用卸插件。

## 标定原生键名

不同固件的 `keyStates` 节点名不同。`engine.args` 一行追加给引擎的参数，2995 实车值已内置：

```text
-keys viewleft=mflMenuDownKeyState,viewright=mflMenuUpKeyState,ok=mflOkKeyState,...
```

拿不准时：把 `engine.args` 临时改成 `-monitor`，引擎会把每帧全部键值与状态写进 `engine.log`，按一下方向盘就知道真名。
`-dry-run` / `-observe` 可以让动作只记日志不执行。

### 电容触摸区（MODE / PTT / 滑条）

2995 的 MODE 触摸区与 PTT 键是电容区，手指按住不放时设备状态机会反复循环
`touched → pressedNormal → longPressNormal1 → touched`，中间还会闪过 100~200 ms 的 `noState`。
逐帧判定会把一次按压切成多次长按（2026-12-09 实车采集：一次 6 秒按压被切成 4 次）。

因此 `fc1` / `fc2` / `fc1up` / `fc1down` 改为按「触点段」判定：

- 触点段只能由 `pressedNormal` / `longPressNormal` 开启，手蹭过去的 `touched` 不启动，避免打方向时误触；
- 段内循环的 `touched` 不打断，段尾只触发一次长按动作；
- `noState` 必须连续 `-cap-release` 毫秒（默认 600）才算真松手；
- 这些键不做轻触 / 双击判定（段尾时长含松手去抖，判不准）。

关掉这套判定用 `-cap-release 0`，回到逐帧旧行为。

## 验证范围

| 项 | 结果 |
|---|---|
| 引擎源码编译（linux/arm64 `CGO_ENABLED=0`）+ `go vet` | 通过 |
| 包内条目、权限、ELF、摘要（`verify_package.py`） | 通过 |
| 生命周期（ready / SIGTERM / 重复 cleanup / 单实例锁） | 开发机生命周期回归通过 |
| 电容区（MODE / PTT）一次按压一次触发 | 2026-12-09 实车 dry-run 通过（修复前一次 6 秒按压被切成 4 次） |
| 2995 实车手势判定（OK / ◀ / ▶ / MODE / PTT） | 实车 dry-run 通过，键名无需重新标定 |
| 2995 实车真动作（切歌 / 音量 / 驾驶模式） | 2026-12-09 实车验收通过（非 dry-run，用户确认） |
| 3001 | 未验证 |

本版本不含 0.4.x 的原生设置页（Java Agent + 菜单 + 页面）。原因：那部分需要原厂 HMI JAR 作为编译输入，
只能以固定摘要的编译输入形式引入，而不进运行包；本条留待后续版本。因此本版本的配置改文件、不开页面。

## 回退

停插件即可回原厂行为；彻底移除用插件管理里的卸载（即 `cleanup.sh`，只回收本插件拉起的 pid，不动别人拉起的 okkey）。
`cleanup.status` 与 `engine.log` 在插件 tmp / data 目录，卸完即消失。

## 许可证

- 插件壳层（manifest / 脚本 / 构建器）：GPL-3.0-only。
- `source/okkey/` 键位引擎：MIT，Copyright (c) 2026 okkey contributors，见 `LICENSE-okkey`。
- 不打包任何原厂 JAR、JVM、字体或固件内容。
