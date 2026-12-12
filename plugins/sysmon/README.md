# 系统监控 / sysmon

在 HMI 最上层显示一颗半透明悬浮卡片，实时给出 CPU、内存、存储占用；轻触展开详情，
长按拖动摆放位置。纯运行时注入，不改固件，停止插件即恢复原状。

- 支持固件：3001（ICAS3 / MIB3，实车验证）；2995 未验证，不声明。
- 依赖：BetterMEB 3.2.0+，HMI 内 Java 8 Attach（原厂 `tools.jar` 不随包分发）。
- 默认关闭自启，安装后在 BetterMEB 打开开关并启动。

## 界面

| 卡片 | 详情 |
|---|---|
| CPU / 内存 / 存储三行进度条与百分比，右上角“轻触展开 · 长按拖动”。 | 900×440 详情页：CPU 各核占用、主频、温度、内存构成、四块分区占用和采集状态。 |

卡片和详情都是半透明圆角 PNG 背景（`hmi/card-bg.png`、`hmi/detail-bg.png`），
通过原厂 `DynamicImage` 加载；缺失时回退纯色面板。

卡片挂在 `DesktopManagerImpl.getScreen()` 根节点的最后一层，按实际 `Screen` 尺寸定位并
clamp，不使用 1680×860 内容区坐标，也不修改原车侧栏、页面或菜单；只是覆盖在它们之上。

## 截图（QEMU 台架，1560×700）

![夜间卡片](docs/card.png)

![详情](docs/detail.png)

## 数据来源

`hmi/collect.sh` 每秒采样一次，原子写入 `/tmp/sysmon-stats`（key=value）：

- CPU：`/proc/stat` 差值，各核占用与总占用；
- 内存：`/proc/meminfo`（总量、可用、缓存、Swap）；
- 负载、运行时间、进程数；
- 存储：`df` 的 `/`、`/data`、`/lge/app_rw`、`/vw`、`/nav`；
- 温度：优先 `/sys/class/thermal`、其次 `hwmon`；实车 AGL 内核两者都没有，
  由 `hmi/qnx_temp.sh` 通过 QNX SSH 读取 `MgrSysInfo` 的 `TEMP:` 日志（CPU/GPU 最高温），
  每 30 秒缓存到 `/tmp/sysmon-qnx-temp`，标记 `temp_src=qnx-tmu`。

> 温度依赖车机上已有的 QNX 凭据（`/data/id6x-traffic-qnx` 或 `/data/screen-off/qnx`），
> 没有凭据时静默跳过，不影响其它指标。

## 安装与启动

1. BetterMEB 安装 `sysmon-1.0.6.tar.gz`；
2. 打开插件开关并启动；
3. 首次注入后约 1–2 秒卡片出现，位置保存在 `hmi/pos.txt`；
4. 更新类或 JAR 后必须**重启 HMI/车机**，注入的同名类不会热替换。

## 使用

- 轻触卡片：展开详情；再次轻触或点详情任意位置：收起；
- 长按拖动：移动卡片，松手后位置持久化；
- 采集停止时卡片右上角显示红色“采集已停止”，恢复后自动变回。

## 诊断

```sh
sh $PLUGIN_DIR/hmi/sensors.sh      # 内核、thermal/hwmon、cpufreq、QNX TMU、stats
cat /tmp/sysmon-stats              # 采集快照
tail /tmp/sysmon-collector.log     # 采集器日志
tail /tmp/bench-sysmon.log         # Agent 日志（install/MONITOR/TAP/TOUCH）
```

Agent 日志带 `build=1.0.6` 和毫秒时间戳；`MONITOR start gen=N` 每次重建监视线程都会打印，
`TAP slop=...`、`TOUCH press...`、`DETAIL open/close` 可定位点击问题。

## 构建

`hmi/agent.jar`、`hmi/launcher.jar` 由维护者从 `source/bench/sysmon/` 编译（Java 8 目标，
`-g:none`，针对 SW3001 HMI/OSGi JAR）后提交；CI 只做可复现打包与校验，因此不依赖固件 JAR
或 Git LFS。改了 Java 源码后需重新编译，并在车机上重启 HMI（同名类不会热替换）。

```sh
python3 -B plugins/sysmon/build.py --output build/sysmon
python3 -B plugins/sysmon/verify_package.py build/sysmon/sysmon-1.0.6.tar.gz
python3 -B -m unittest discover -s plugins/sysmon/tests -v
```

打包保持 gzip mtime=0、USTAR、uid/gid/mtime 固定、`.sh` 0755、其余 0644；安装包不含厂商
JAR、源码、商店描述或构建脚本，并附带 SHA-256 校验文件。CI 运行测试、打包与包核验，`main`
发布任务再上传 Release、固定包提交并更新商店目录。

## 验证范围

- 台架：QEMU ICAS3 HMI（1560×700），完成卡片/详情/拖动/点击、采集、包构建与校验；
- 实车：ID.6 X ICAS3 S3001，验证卡片显示、轻触展开/收起、拖动、温度 55–56 °C；
- 未验证：2995、休眠/冷启动长期稳定性、HMI 冷启动后的首次注入时延。

## 风险与回退

温度读取只做 QNX 只读日志查询，不写 QNX 侧状态；插件停止时先停采集器，再注销菜单和视图。
停止后确认 `$PLUGIN_TMP_DIR/cleanup.status` 为 `CLEAN` 再卸载或换版本；清理失败会保留
`FAILED` 与恢复上下文，可重复执行 cleanup 后重试。重启 HMI 会清除所有运行时注入。

## 作者与许可

作者：Kingman。许可：MIT，见 [LICENSE](LICENSE)。面板 PNG 由仓库内脚本生成，不含原厂字体或图片。
