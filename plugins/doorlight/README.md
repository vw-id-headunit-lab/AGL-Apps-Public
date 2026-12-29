# 门开灯效联动（doorlight）v1.0.0

BetterMEB 进程插件：读取车门状态，按“左门 / 右门 / 双门”联动 ID.Light 红色灯效。由 doorlight 教程脚本（v4.1-opt）改成商店受管版本，规则与接口不变，只增删本插件自己的灯效队列项；不改固件、不改车辆配置或任何系统文件。

## 功能规则

| 车门状态 | 灯效 | purpose |
|---|---|---|
| 四门全关 | 熄灭（撤掉自己的队列项） | — |
| 仅左侧开（`frontLeft` / `backLeft`） | 左侧红 | 60 `b71063bf-ca21-5481-a41a-a7f02c175adb` |
| 仅右侧开（`frontRight` / `backRight`） | 右侧红 | 62 `def37efe-ef9a-5bf8-a54c-a2ccdb043e0b` |
| 左右两侧同时开 | 中间红 | 64 `dc8c29b9-6536-54e0-93ad-fdfe888da798` |

- `bonnet`（前舱盖）、`trunkLid`（尾门）不算车门，不触发灯效。
- 只在门状态变化时发一次请求；门开着不动时不发任何写请求。
- 1 秒 1 次 `GET /vehicledynamics/doorsStatus/`（原版实测上限，更快会导致中控屏/小仪表屏闪）。
- 读门状态失败时保持现状，下一轮自动重试；恢复后记一条 `read recovered`。

## 设置项（3 个开关，默认全开，实时生效）

| key | 界面名称 | 默认 | 说明 |
|---|---|---|---|
| `left-enabled` | 左门亮灯 | 开 | 关掉后，仅左门打开不亮灯（左红 60） |
| `right-enabled` | 右门亮灯 | 开 | 关掉后，仅右门打开不亮灯（右红 62） |
| `both-enabled` | 双门中红 | 开 | 关掉后，左右两侧同时开不亮灯（中红 64） |

- 开关随 `config.json` 在 1 秒内生效；关掉后对应场景立即熄灭，不需要重启插件。
- 场景互斥：双门同时开时只按“双门中红”开关判定，不再回落到单侧灯效。
- 关闭双门中红但双门同时开时不亮；只剩单侧开门时仍按单侧开关点亮。

## 兼容性与验证范围

| 固件 | 状态 | 说明 |
|---|---|---|
| 2995 | 原版逻辑实车使用 | 原 doorlight v4.1-opt 教程脚本的规则与接口未改；本商店版新增开关、`ready` 与退出清理，装车后请确认一次启停与开关 |
| 3001 | **已实车验证（v1.0.0 商店包）** | 实车验证通过：左红 / 右红 / 双门中红、关门熄灭与 3 个开关正常；固件静态核对见下表 |

3001 核对依据（2995 对比 3001 固件镜像）：

| 依赖 | 2995 | 3001 | 依据 |
|---|---|---|---|
| 车门状态 `http://[fd53:7cb8:383:3::73]:49525/vehicledynamics/doorsStatus/` | 有 | 有 | 服务实现 `dcvd_app` 两版仅 build-id 与构建路径串不同，`doorsStatus` 解析代码一致 |
| 49525 防火墙白名单 | 有 | 有 | `etc/pf/40_filter_2_whitelist_*.conf` 两版哈希相同 |
| SmartLight `http://[fd53:7cb8:383:3::73]:49520/smartlight/queuedpurposes` | 有 | 有 | `SmartLightConfig.json`、白名单规则两版一致 |
| purpose 60 / 62 / 64 的 UUID | 有 | 有 | 只出现在 `iSSW_SmartLight_App`，UUID 及相邻的 `left / right / middle` 上下文两版相同 |
| `vehicledynamics` SAI 规范与 mock JSON | 有 | 有 | 两版哈希相同 |

## 上实车核对

3001 已按下列项目实车验证通过；2995 上本商店包（新增开关、`ready` 与退出清理）建议装车后确认一次：

1. 打开左前门：应亮左侧红；关门熄灭。
2. 打开右前门：应亮右侧红；双门同时开：应亮中间红。
3. 在 BetterMEB 设置页关掉某一开关：对应场景不再亮灯（打开状态也会立即熄灭）。
4. 日志 `$PLUGIN_DATA_DIR/doorlight.log` 应能看到 `POST left(60)` / `POST right(62)` / `POST mid(64)` 与 `DELETE ...`；就绪后 `$PLUGIN_TMP_DIR/ready` 存在。

## 安装、启动、停止、卸载

- 安装前：若车上仍保留旧版手动部署（`/data/smartlight-door`，由 `/data/lge/wlan/boot-extras.sh` 自启），请先按原 doorlight 教程的 rollback 停用，再启用本插件；两套同时运行会争抢同一批队列项。
- 与 idlight-speed-warn 同时启用：两者 purpose 不同（54 对 60/62/64）、队列项各自独立；同时触发时最终显示由 SmartLight 服务决定，可只开其一也可都开来实测。
- 安装：BetterMEB Web「本地安装」上传 `doorlight-<版本>.tar.gz`（带 `sponsor` 赞赏码，按提示确认），或在商店搜索安装。
- 默认关闭自启（`autostart: false`）：安装后在 BetterMEB 插件页手动启动；需要每次上车自动运行就打开自启。
- 停止：等待 `ready` 就绪后由宿主停止（`stop_timeout_sec: 20`）；退出时删除本插件队列项并写 `cleanup.status`。
- 卸载：宿主执行 `cleanup.sh` 兜底清理（幂等）；不删除日志，不改任何系统文件。

## 工作原理与文件

- `run.sh`：插件入口，设置路径后 `exec` 到 `payload/doorlight.sh serve`。
- `cleanup.sh`：独立清理入口，`payload/doorlight.sh cleanup`。
- `payload/doorlight.sh`：门状态轮询、3 个开关解析、灯效投递与清理；单进程内建解析门状态与配置，无成串子进程。
- 启动时先清理 purpose 60/62/64 的遗留队列项（异常退出或旧版残留），退出时再清理一次；不触碰其它 purpose 的队列项。
- 日志在 `$PLUGIN_DATA_DIR/doorlight.log`，超过 256 KB 轮转为 `.log.1`。

## 作者、赞赏与风险

- 作者：qdlrc（Cc）。原 doorlight 教程脚本作者。请尊重成果，在此基础开发请注明出处。
- 赞赏：自愿，感谢支持；赞赏码见 `manifest.json` 的 `sponsor`。
- 许可证：MIT，见 `LICENSE`。
- 风险：本项目只读车门状态、只增删 purpose 60/62/64 的队列项。调试有风险，修改车机请自担；3001 已实车验证通过，2995 上本商店包装车后请先确认一次启停、开关与清理。
