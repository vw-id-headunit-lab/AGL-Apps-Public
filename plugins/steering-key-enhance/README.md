# Steering Key Enhance（方向盘按键增强，steering-key-enhance）

BetterMEB 进程插件。给方向盘上的两个按键加上原车没有的功能，只读写车机本机的 HMI 接口，不修改任何原厂文件。

## 功能

| 按键 | 场景 | 行为 |
| --- | --- | --- |
| 语音键（PTT） | 有来电 / 通话中 | 接听或挂断，并且不唤醒任何语音助手（原车、投屏都设为未就绪） |
| 语音键（PTT） | 空闲，CarLife / CarPlay 在前台 | 唤醒投屏语音（手机上的语音助手） |
| 语音键（PTT） | 空闲，原车界面 | 原车语音 |
| OK 键 | CarLife 会话正在播放或暂停 | 切换播放 / 暂停 |

实现方式：两个守护进程每 0.3 秒读取一次按键状态接口 `http://[::1]:49611/input/keyStates/`，发现“按下”边沿后再决定动作；同一次物理按键只触发一次，两次触发至少间隔 1 秒（语音键 2 秒）。

- 语音键通话守护：读取 `/phone/calls/` 与 `/smartphoneintegration/calls/`，向 `callStateTransitions` 发送 accept / hangup；并按“是否有通话、CarLife 是否在前台”调整 `speechactivationcontroller` 里各语音助手的 `isClientReady`，从而决定语音键归谁。
- OK 键媒体守护：仅当投屏会话为 `baiduCarlife` 且有当前播放项时，向 `/smartphoneintegration/keyEvents/<id>` 发送 playPause 或 play，3 秒后回读播放状态确认。事件 UUID 每次服务启动都会重新分配，所以守护在按键时按 keyId（`playPause` / `play`）从 `/smartphoneintegration/keyEvents/` 目录现查当前 UUID 再发送，不使用固定 UUID——重启 HMI、换车机后不会因为 ID 变化而失效。

## 适用范围

- ICAS3 车机，系统版本 2995（在 ID.3 上实测）。
- 依赖车机 HMI 的本机 REST 接口，其它版本未测试。
- 车机需安装 BetterMEB，本插件默认不开机自启。

## 安装与旧版清理

**安装前必须先卸载以前手动部署的同名守护**，否则新旧两个进程会对同一次按键各发一次指令（例如来电时接通后立刻被挂断）。在车机上执行：

```sh
systemctl disable --now ptt-phone-daemon.service ok-media-daemon.service 2>/dev/null
rm -f /etc/systemd/system/ptt-phone-daemon.service /etc/systemd/system/ok-media-daemon.service
systemctl daemon-reload
```

并从自启脚本（hook.sh）里删掉启动这两个守护的两行。插件启动时如果发现旧版仍在运行会拒绝启动，日志里会写明原因。

## 开关

插件数据目录（`PLUGIN_DATA_DIR`）下可放置 `config.json`，三个开关默认都是开启，缺少文件或缺少某一项时按开启处理：

```json
{"pttCall": true, "pttVoice": true, "okMedia": true}
```

| 开关 | 关闭后的效果 |
| --- | --- |
| `pttCall` | 语音键不再接听 / 挂断 |
| `pttVoice` | 不再调整语音助手归属，语音键始终是原车语音 |
| `okMedia` | OK 键不再控制播放 / 暂停 |

修改后在 BetterMEB 里重启插件生效。

## 已知问题

- **OK 键会串扰仪表显示**：按 OK 键时，仪表仍会切换行驶数据页（累计 → 自上次充电起 → 自启动起）。这是原车把 OK 键同时交给了仪表，Linux 侧没有可以关闭它的接口，本插件只能控制投屏的播放 / 暂停，拦不住仪表翻页。缓解办法：把仪表停在导航或驾驶辅助页面，这几页不会被 OK 键切走。
- OK 键只对百度 CarLife 生效，CarPlay 会话未验证。
- **OK 键状态偶尔读不到**：有个别时段 `mflOkKeyState` 在按键状态接口里不上报（12 月 5 日中午到 7 日上午持续读不到，7 日中午自行恢复），此期间 OK 键不会触发播放 / 暂停，原因未查明；语音键没有出现同样的问题，同一时段照常工作。
- 语音键归属靠切换语音助手的就绪状态实现，依赖 HMI 在线；HMI 重启后守护会自动按新状态继续调整。
- 插件停止时会停止守护，并确认各语音助手恢复为就绪；如果此时 HMI 不在线，则无需恢复，HMI 下次启动即为原厂状态。

## 验证范围

已在实车验证：语音键在来电、通话、空闲（原车界面 / CarLife 前台）三种场景下的行为；OK 键播放 / 暂停无重复触发。未验证：CarPlay 会话、2995 以外的系统版本。

## 恢复

在 BetterMEB 里停止或卸载插件即可，停止时守护结束、语音助手恢复就绪。日志和开关文件保留在插件数据目录，可手动删除：

```sh
rm -rf "$PLUGIN_DATA_DIR"
```
