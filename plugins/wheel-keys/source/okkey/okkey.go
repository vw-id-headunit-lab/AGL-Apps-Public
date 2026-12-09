package main

// 方向盘键位引擎（okkey）——2026-12-06 重建版，目标行为等价于车上运行的 v1.20.0。
//
// 职责边界：本进程只做「读原厂键状态 → 判定手势 → 执行动作」，
// 配置由 wheel-keys 插件写入 keymap.json（每 2 秒看一次内容摘要）。
// 播放/音量/驾驶模式/空调/导航的实现见 actions.go，全部按 2995 上已验证的通道走。

import (
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync/atomic"
	"syscall"
	"time"
)

const (
	defaultKeymapPath = "/data/work/viewmode/keymap.json"
	defaultURL        = "http://[::1]:49611/input/keyStates/"
	defaultLogPath    = "/tmp/okkey.log"
	defaultTrigger    = "/data/work/viewmode/trigger"
	pollInterval      = 60 * time.Millisecond
)

const version = "1.21.0-rebuild"

// 默认键名到原厂 keyStates 节点的映射；可用 -keys 覆盖。
// 同一 id 可给多个候选节点，运行期自动挑第一个真实存在的。
var defaultNodes = map[string][]string{
	"viewleft":  {"mflSideMenuLeftKeyState"},
	"viewright": {"mflSideMenuRightKeyState"},
	"ok":        {"iid_common_confirmation_target_virtual_state", "mflUpKeyState"},
	"prev":      {"mflNextPreviousWheelState"},
	"next":      {"mflNextPreviousWheelState"},
	"fc1":       {"mflFasKeyState"},
	"fc2":       {"mflPttKeyState", "pttInputTarget_virtual_state"},
	"fc1up":     {"mflFasWheelState"},
	"fc1down":   {"mflFasWheelState"},
}

// 期望值：同一条滑条要按方向区分，靠精确匹配 advancedState。
var expectedValue = map[string]string{
	"fc1up":   "1tickup",
	"fc1down": "1tickdown",
}

var (
	flagKeymap    = flag.String("keymap", defaultKeymapPath, "keymap.json 路径")
	flagURL       = flag.String("url", defaultURL, "原厂 keyStates 接口")
	flagLog       = flag.String("log", defaultLogPath, "日志文件")
	flagTrigger   = flag.String("trigger", defaultTrigger, "插件下发场景用的触发文件")
	flagObserve   = flag.Bool("observe", false, "只记录不改动作（实车采集用）")
	flagMonitor   = flag.Bool("monitor", false, "打印每一帧全部键值（采集键名用）")
	flagDryRun    = flag.Bool("dry-run", false, "动作只写日志，不真的执行")
	flagLong      = flag.Duration("long", 0, "覆盖所有键的长按阈值（0=用 keymap 里的 holdms）")
	flagFC1Strict = flag.Bool("fc1-strict", true, "FAS 触摸区只认 pressedNormal/longPressNormal，不接受 touched")
	flagKeys      = flag.String("keys", "", "覆盖键名映射，形如 viewleft=mflX,ok=mflY")

	// --- 1.18.1 兼容参数：车上 start-okkey.sh 与老脚本按这些名字传参 ---
	flagOkName    = flag.String("ok-name", "", "OK 键节点名（1.18.1）")
	flagNextName  = flag.String("next-name", "", "下一曲键节点名（1.18.1）")
	flagPrevName  = flag.String("prev-name", "", "上一曲键节点名（1.18.1）")
	flagFC1Name   = flag.String("fc1-name", "", "FAS 触摸区节点名（1.18.1）")
	flagFC1UpName = flag.String("fc1up-name", "", "FAS 滑条节点名（1.18.1）")
	flagFC1UpTick = flag.String("fc1up-tick", "1TickUp", "滑条向右的原始值（1.18.1）")
	flagViewHold  = flag.Duration("view-hold", 1000*time.Millisecond, "VIEW 长按阈值（1.18.1）")
	flagOkHold    = flag.Duration("ok-hold", 600*time.Millisecond, "OK 长按阈值（1.18.1）")
	flagViewCmd   = flag.String("view-cmd", "", "VIEW 长按要执行的命令（1.18.1）")
	flagCallOk    = flag.Bool("call-ok", false, "OK 键接管来电接听/挂断（1.18.1）")
	flagKeyIDs    = flag.String("key-ids", "", "只处理列出的键，逗号分隔（1.18.1）")
	flagMinGap    = flag.Duration("min-gap", 380*time.Millisecond, "两次轻触的间隔上限（1.18.1）")
	flagAdbLib    = flag.String("adb-lib", adbLibPath, "adb 依赖库路径（1.18.1）")
	flagTickEvery = flag.Duration("tick-interval", pollInterval, "轮询间隔（1.18.1）")
	flagVersion   = flag.Bool("version", false, "打印版本后退出（1.18.1）")
	flagSelfTest  = flag.Bool("view-selftest", false, "自检：打印一次键位表后退出（1.18.1）")
)

func main() {
	flag.Parse()
	if *flagVersion {
		fmt.Printf("okkey v%s (1.18.1 兼容)\n", version)
		return
	}
	if err := openLog(*flagLog); err != nil {
		fmt.Fprintln(os.Stderr, "open log:", err)
		os.Exit(1)
	}
	defer closeLog()

	applyCompatFlags()
	names := resolveNames(*flagKeys)
	applyThresholdOverrides()
	logf("启动 version=%s observe=%v dryrun=%v interval=%v", version, *flagObserve, *flagDryRun, pollInterval)
	logf("键名映射 %s", summaryNames(names))

	config := newConfig(*flagKeymap)
	active = config
	if *flagObserve {
		atomic.StoreInt32(&observing, 1)
	}
	stop := make(chan struct{})
	triggerLoop(stop)

	client := &http.Client{Timeout: 1500 * time.Millisecond}
	var prev keySnap = keySnap{}
	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)

	for {
		select {
		case <-sig:
			logf("收到退出信号")
			close(stop)
			return
		case <-ticker.C:
		}
		cur, err := fetchKeyStates(client, *flagURL)
		if err != nil {
			if !isTransient(err) {
				logf("读取键状态失败: %v", err)
			}
			continue
		}
		if *flagMonitor {
			logf("帧 %s", summaryNames(cur))
		}
		km := config.current()
		if km == nil || !km.Enabled {
			prev = cur
			continue
		}
		handleTriggers(km, prev, cur, names, time.Now())
		prev = cur
	}
}

// --- keySnap：节点名 → 当前状态 ---

type keySnap map[string]string

func fetchKeyStates(client *http.Client, url string) (keySnap, error) {
	response, err := client.Get(url)
	if err != nil {
		return nil, err
	}
	defer response.Body.Close()
	if response.StatusCode != 200 {
		return nil, fmt.Errorf("status %d", response.StatusCode)
	}
	body, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
	if err != nil {
		return nil, err
	}
	var parsed struct {
		Data []struct {
			Name          string `json:"name"`
			AdvancedState string `json:"advancedState"`
			SimpleState   string `json:"simpleState"`
		} `json:"data"`
	}
	if err := json.Unmarshal(body, &parsed); err != nil {
		return nil, fmt.Errorf("解析 keyStates: %w", err)
	}
	snap := keySnap{}
	for _, item := range parsed.Data {
		state := item.AdvancedState
		if state == "" {
			state = item.SimpleState
		}
		snap[item.Name] = strings.ToLower(state)
	}
	return snap, nil
}

func isTransient(err error) bool {
	text := err.Error()
	return strings.Contains(text, "connection refused") || strings.Contains(text, "status 503")
}

// isPress：只要设备报的是“正在按着”的任一档都算按下。
// v1.20.0 的修复就在这里——longPressNormal1/2/3 必须算按住，不能当松手。
func isPress(state string) bool {
	if state == "" || state == "nostate" {
		return false
	}
	for _, prefix := range []string{"pressed", "longpress", "touched", "down", "1tick"} {
		if strings.HasPrefix(state, prefix) {
			return true
		}
	}
	return false
}

// isStrictPress：只认设备自己升级出来的按下态，手搭上去的 touched 不算。
func isStrictPress(state string) bool {
	return strings.HasPrefix(state, "pressednormal") || strings.HasPrefix(state, "longpressnormal")
}

// viewPressed：VIEW 摇杆是实体键，pressed 与 longPress 都算。
func viewPressed(state string) bool { return isPress(state) }

// --- 1.18.1 兼容参数落地 ---

func applyCompatFlags() {
	if *flagOkName != "" {
		defaultNodes["ok"] = []string{*flagOkName}
	}
	if *flagNextName != "" {
		defaultNodes["next"] = []string{*flagNextName}
	}
	if *flagPrevName != "" {
		defaultNodes["prev"] = []string{*flagPrevName}
	}
	if *flagFC1Name != "" {
		defaultNodes["fc1"] = []string{*flagFC1Name}
	}
	if *flagFC1UpName != "" {
		defaultNodes["fc1up"] = []string{*flagFC1UpName}
		defaultNodes["fc1down"] = []string{*flagFC1UpName}
	}
	if *flagFC1UpTick != "" {
		expectedValue["fc1up"] = strings.ToLower(*flagFC1UpTick)
		expectedValue["fc1down"] = "1tickdown"
	}
	if *flagMinGap > 0 {
		doubleGap = *flagMinGap
	}
	if *flagAdbLib != "" {
		adbLibPathOverride = *flagAdbLib
	}
}

func applyThresholdOverrides() {
	if *flagViewHold > 0 {
		thresholdOverride["viewleft"] = *flagViewHold
		thresholdOverride["viewright"] = *flagViewHold
	}
	if *flagOkHold > 0 {
		thresholdOverride["ok"] = *flagOkHold
	}
}

// --- 键名解析 ---

func resolveNames(spec string) map[string]string {
	candidates := map[string][]string{}
	for id, list := range defaultNodes {
		candidates[id] = append([]string{}, list...)
	}
	if spec != "" {
		for _, pair := range strings.Split(spec, ",") {
			pair = strings.TrimSpace(pair)
			if i := strings.Index(pair, "="); i > 0 {
				id := pair[:i]
				if _, ok := candidates[id]; ok || true {
					candidates[id] = []string{pair[i+1:]}
				}
			}
		}
	}
	names := map[string]string{}
	for id, list := range candidates {
		names[id] = list[0]
	}
	return names
}

func summaryNames(names map[string]string) string {
	parts := make([]string, 0, len(names))
	for id := range names {
		parts = append(parts, id+"="+names[id])
	}
	return strings.Join(parts, " ")
}

// --- 配置热加载 ---

type config struct {
	path      string
	loaded    *kmFile
	digest    [32]byte
	checked   time.Time
	hasLoaded bool
}

func newConfig(path string) *config { return &config{path: path} }

var active *config

func currentConfig() *config { return active }

// current 返回生效配置。内容没变时只更新时间戳，不重建键位状态——
// 旧版每 2 秒重写 keymap.json 时会把按住计时清零，长按永远轮不到。
func (c *config) current() *kmFile {
	if time.Since(c.checked) < 2*time.Second {
		return c.loaded
	}
	c.checked = time.Now()
	data, err := os.ReadFile(c.path)
	if err != nil {
		if c.hasLoaded {
			logf("配置文件消失，沿用上一版")
		}
		return c.loaded
	}
	sum := sha256.Sum256(data)
	if c.hasLoaded && sum == c.digest {
		return c.loaded
	}
	var parsed kmFile
	if err := json.Unmarshal(data, &parsed); err != nil {
		logf("解析 %s 失败，沿用上一版: %v", c.path, err)
		return c.loaded
	}
	c.loaded, c.digest, c.hasLoaded = &parsed, sum, true
	if parsed.Enabled {
		logf("[键位] 配置已加载 enabled=%v 键=%d 序列=%d 场景=%d",
			parsed.Enabled, len(parsed.Keys), len(parsed.Sequences), len(parsed.Scenes))
	} else {
		logf("[键位] 配置已加载但 enabled=false，按键不接管")
	}
	return c.loaded
}

// --- 场景触发文件（设置页点场景时由插件原子写入）---

func triggerLoop(stop chan struct{}) {
	go func() {
		var last string
		for {
			select {
			case <-stop:
				return
			default:
			}
			data, err := os.ReadFile(*flagTrigger)
			if err == nil {
				line := strings.TrimSpace(string(data))
				if line != "" && line != last {
					last = line
					if fields := strings.Fields(line); len(fields) > 0 {
						logf("[场景] 触发文件 %s", fields[0])
						dispatchAction("scene." + fields[0])
					}
				}
			}
			time.Sleep(500 * time.Millisecond)
		}
	}()
}

// --- 日志 ---

var logFile *os.File
var logMu chan struct{} // 串行化写

func openLog(path string) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644)
	if err != nil {
		return err
	}
	logFile = file
	logMu = make(chan struct{}, 1)
	return nil
}

func closeLog() {
	if logFile != nil {
		_ = logFile.Close()
	}
}

func logf(format string, args ...any) {
	line := fmt.Sprintf(format, args...)
	stamp := time.Now().Format("2006-01-02 15:04:05.000")
	fmt.Fprintln(os.Stderr, stamp+" "+line)
	if logFile == nil {
		return
	}
	logMu <- struct{}{}
	_, _ = logFile.WriteString(stamp + " " + line + "\n")
	<-logMu
}

// --- 观察模式：动作只记录不执行 ---

var observing int32
