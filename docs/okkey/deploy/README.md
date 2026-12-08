# 离线部署（无插件宿主）

适用于已 root、可读写 `/data/work` 与 `/data/lge/wlan/hook-extra.sh` 的 ICAS3 车机（实测 SW2995）。

```sh
# 1) 拷到车机（旧版 dropbear 必须用 -O，否则 Connection closed）
scp -O okkey deploy/*.sh root@<车机IP>:/data/work/okkey/

# 2) 安装（写开机钩子 + 立即启动）
sh /data/work/okkey/install.sh

# 3) 状态
sh /data/work/okkey/status.sh

# 4) 配置（可选）
cp keymap.example.json /data/work/viewmode/keymap.json
```

开机自启写在 `/data/lge/wlan/hook-extra.sh` 的 `exit 0` 之前（先备份为 `hook-extra.sh.bak.okkey`，已有条目则幂等跳过）；
卸载用 `uninstall.sh`，只摘自己写进去的那一行，不动其它补丁。

日志：`/tmp/okkey.log`（超过 256KB 轮转为 `.1`）、`/tmp/okkey.pid`。
