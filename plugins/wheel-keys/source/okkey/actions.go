package main

// 动作执行层：与 1.18.1 执行器保持同一套通道（端点、文件、intent 都按二进制里核对过的常量）。
//
//	媒体    : http://[::1]:49533/smartphoneintegration/keyEvents/  （失败回落 VIWI 49611 → adb）
//	音量    : adb keyevent 24 / 25
//	驾驶模式 : /data/work/drivemode.sh <mode>
//	空调    : http://127.0.0.1:<bridge>/ac?on=1|0   bridge 端口读 /data/work/wk-bridge.port
//	导航    : http://127.0.0.1:<bridge>/nav?to=home|stop，失败回落 bydautomap:// intent
//	电话    : http://[::1]:49530/phone/calls/        （-call-ok 时用）
//
// 任何一路失败都会写日志并继续尝试下一级，不静默吞掉。

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"sync/atomic"
	"time"
)

const (
	viwiInputBase  = "http://[::1]:49611"
	viwiAndroid    = viwiInputBase + "/androidcontrol/keyEvents/"
	mediaKeyURL    = "http://[::1]:49533/smartphoneintegration/keyEvents/"
	phoneURL       = "http://[::1]:49530/phone/calls/"
	bridgePortFile = "/data/work/wk-bridge.port"
	navLogFile     = "/data/work/wk-nav.txt"
	defaultBridge  = "49789"
	drivemodeCmd   = "/data/work/drivemode.sh"
	adbPaths       = "/data/work/carnet/adb"
	adbLibPath     = "/data/work/carnet/lib"
)

var httpClient = &http.Client{Timeout: 1200 * time.Millisecond}

// adbLibPathOverride 允许用 -adb-lib 覆盖 LD_LIBRARY_PATH（1.18.1 兼容）。
var adbLibPathOverride = ""

// simpleAction 执行单个动作；返回错误表示这一路彻底失败。
func simpleAction(action string) error {
	if atomic.LoadInt32(&observing) == 1 || *flagDryRun {
		logf("[dry] 动作 %s", action)
		return nil
	}
	switch action {
	case "media.playpause":
		return mediaKey("playPause", "85")
	case "media.prev":
		return mediaKey("previous", "88")
	case "media.next":
		return mediaKey("next", "87")
	case "volume.up":
		return adbKeyevent("24")
	case "volume.down":
		return adbKeyevent("25")
	case "dm.comfort", "dm.sport", "dm.eco", "dm.custom":
		return runDrivemode(strings.TrimPrefix(action, "dm."))
	case "ac.on":
		return bridgeGet("/ac?on=1")
	case "ac.off":
		return bridgeGet("/ac?on=0")
	case "nav.home":
		return navGo("home", "bydautomap://openFavorite", "bydautomap://keywordNavi?keyword=回家")
	case "nav.stop":
		return navGo("stop", "bydautomap://naviExit")
	case "phone.endcall":
		return phoneEndCall()
	default:
		logf("[WARN] 未知动作 %q，忽略", action)
		return nil
	}
}

// mediaKey 先走 49533 的 smartphone integration，失败回落 VIWI 49611，再兜底 adb keyevent。
func mediaKey(key, keyevent string) error {
	for _, endpoint := range []string{mediaKeyURL, viwiAndroid} {
		if err := postJSON(endpoint, map[string]any{"key": key, "state": "down"}); err == nil {
			_ = postJSON(endpoint, map[string]any{"key": key, "state": "up"})
			logf("[OK] media.%s 已投递（%s）", key, endpoint)
			return nil
		} else {
			logf("[WARN] media.%s 经 %s 失败: %v", key, endpoint, err)
		}
	}
	return adbKeyevent(keyevent)
}

func runDrivemode(mode string) error {
	if !atomic.CompareAndSwapInt32(&busy, 0, 1) {
		logf("[WARN] 上一次切换还没结束，忽略 %s", mode)
		return nil
	}
	defer atomic.StoreInt32(&busy, 0)
	if _, err := os.Stat(drivemodeCmd); err != nil {
		return fmt.Errorf("缺少 %s: %w", drivemodeCmd, err)
	}
	start := time.Now()
	out, err := exec.Command("/bin/sh", drivemodeCmd, mode).CombinedOutput()
	text := strings.TrimSpace(string(out))
	if len(text) > 300 {
		text = text[len(text)-300:]
	}
	logf("[OK] drivemode %s -> %.120s err=%v 耗时%v", mode, text, err, time.Since(start).Round(100*time.Millisecond))
	return err
}

// bridge 端口从 /data/work/wk-bridge.port 读，读不到才用默认 49789。
func bridgePort() string {
	data, err := os.ReadFile(bridgePortFile)
	if err == nil {
		if port := strings.TrimSpace(string(data)); port != "" {
			return port
		}
	}
	return defaultBridge
}

func bridgeGet(path string) error {
	url := "http://127.0.0.1:" + bridgePort() + path
	response, err := httpClient.Get(url)
	if err != nil {
		return fmt.Errorf("桥 %s 失败: %w", url, err)
	}
	defer response.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(response.Body, 4096))
	if response.StatusCode >= 400 {
		return fmt.Errorf("桥 %s 返回 %d", url, response.StatusCode)
	}
	logf("[OK] 桥 %s", path)
	return nil
}

// navGo 先走桥，失败按 intent 顺序回落；结果另写 wk-nav.txt 便于排查。
func navGo(target string, intents ...string) error {
	var lastErr error
	if err := bridgeGet("/nav?to=" + target); err == nil {
		writeNavLog(target, "bridge")
		return nil
	} else {
		lastErr = err
		logf("[WARN] 导航 %s 桥失败: %v", target, err)
	}
	for _, intent := range intents {
		if err := adbStartActivity(intent); err != nil {
			lastErr = err
			continue
		}
		writeNavLog(target, intent)
		return nil
	}
	return fmt.Errorf("导航 %s 全部通道失败: %w", target, lastErr)
}

func writeNavLog(target, channel string) {
	line := fmt.Sprintf("%s %s %s\n", time.Now().Format("2006-01-02 15:04:05"), target, channel)
	_ = appendFile(navLogFile, line)
}

func appendFile(path, line string) error {
	handle, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644)
	if err != nil {
		return err
	}
	defer handle.Close()
	_, err = handle.WriteString(line)
	return err
}

func phoneEndCall() error {
	if err := postJSON(phoneURL, map[string]any{"action": "endCall"}); err == nil {
		logf("[OK] 挂断已投递")
		return nil
	} else {
		logf("[WARN] 挂断经 %s 失败: %v，回落 adb", phoneURL, err)
	}
	return adbKeyevent("6")
}

func postJSON(url string, body map[string]any) error {
	payload, err := json.Marshal(body)
	if err != nil {
		return err
	}
	request, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	request.Header.Set("Content-Type", "application/json")
	response, err := httpClient.Do(request)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(response.Body, 4096))
	if response.StatusCode >= 400 {
		return fmt.Errorf("status %d", response.StatusCode)
	}
	return nil
}

// adb 通道：AGL 上的 adb 需要显式带库路径，二进制在 /data/work/carnet。
func adbAvailable() bool {
	if _, err := os.Stat(adbPaths); err != nil {
		return false
	}
	return true
}

func adbRun(args ...string) (string, error) {
	if !adbAvailable() {
		return "", errors.New("adb 不可用")
	}
	cmd := exec.Command(adbPaths, args...)
	libPath := adbLibPath
	if adbLibPathOverride != "" {
		libPath = adbLibPathOverride
	}
	cmd.Env = append(os.Environ(), "LD_LIBRARY_PATH="+libPath)
	out, err := cmd.CombinedOutput()
	return strings.TrimSpace(string(out)), err
}

func adbKeyevent(code string) error {
	out, err := adbRun("shell", "input", "keyevent", code)
	logf("[OK] keyevent %s err=%v out=%.80q", code, err, out)
	if err != nil {
		return fmt.Errorf("keyevent %s: %w", code, err)
	}
	return nil
}

func adbStartActivity(uri string) error {
	_, err := adbRun("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", uri)
	return err
}

func runCommandString(command string) {
	if atomic.LoadInt32(&observing) == 1 || *flagDryRun {
		logf("[dry] exec %s", command)
		return
	}
	out, err := exec.Command("/bin/sh", "-c", command).CombinedOutput()
	text := strings.TrimSpace(string(out))
	if len(text) > 200 {
		text = text[len(text)-200:]
	}
	logf("[OK] exec %q err=%v out=%q", command, err, text)
}
