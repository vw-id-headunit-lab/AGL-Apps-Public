package main

// 键位状态机：按下 / 长按 / 轻触 / 双击 / 序列 / 和弦，以及场景编排。
// 判定口径按 2995 实车口径：
//   设备状态序列 = noState → touched → pressedNormal → longPressNormal1 → longPressNormal2 → noState
//   longPressNormal* 必须算“按住不放”（旧版在这里误判成松手，长按永远轮不到）
//   轻碰窗口跟随 holdms（不再固定 600ms，否则 600~holdms 之间是死区）

import (
	"flag"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var doubleGap = 380 * time.Millisecond // 两次轻触之间的间隔上限（-min-gap 可覆盖）

const (
	seqGap   = 900 * time.Millisecond // 序列两击的总窗口
	sceneGap = 400 * time.Millisecond // 场景内动作间隔
	chordGap = 260 * time.Millisecond // 和弦：OK 按住时另一键的短按
	minHold  = 200 * time.Millisecond // 长按阈值下限，防止配置写 0 时狂触发
)

// id 顺序即判定顺序，也是设置页卡片顺序。
var engineIDs = []string{"viewleft", "viewright", "ok", "prev", "next", "fc1", "fc2", "fc1up", "fc1down"}

// 轻触没有意义、只按一次的键（滑条 tick 与方向键）。
var noShortIDs = map[string]bool{"fc1up": true, "fc1down": true}

// 电容触摸区：只接受设备升级后的按下态，搭手/余电（touched）不算。
var strictIDs = map[string]bool{"fc1": true}

// 电容触摸区（MODE / PTT / 滑条）：手指按住不放时，设备状态机会反复循环
// touched → pressedNormal → longPressNormal1 → touched，中间还会闪过几十毫秒的
// noState。若逐帧判定，一次按压会被切成多次“长按”，动作也跟着重复触发。
// 这些键改为按“触点段”判定：段由 pressedNormal 开启，段内 touched 不打断，
// noState 连续 -cap-release 毫秒才认为松手。
var capIDs = map[string]bool{"fc1": true, "fc2": true, "fc1up": true, "fc1down": true}

// flagCapRelease 松手判定窗口：noState 连续这么久才算真松手；0 关闭，回到逐帧旧行为。
var flagCapRelease = flag.Int("cap-release", 600, "电容触摸区（MODE/PTT）松手判定：noState 连续多少毫秒才算真松手（0=关闭该判定）")

type kmBinding struct {
	Hold   string `json:"hold"`
	HoldMS int    `json:"holdms"`
	Double string `json:"double"`
	Short  string `json:"short"`
}

type kmScene struct {
	Label   string   `json:"label"`
	Actions []string `json:"actions"`
}

type kmFile struct {
	Enabled   bool                  `json:"enabled"`
	Feedback  bool                  `json:"feedback"`
	Keys      map[string]*kmBinding `json:"keys"`
	Sequences map[string]string     `json:"sequences"`
	Scenes    map[string]*kmScene   `json:"scenes"`
}

func (k *kmFile) binding(id string) *kmBinding {
	if k == nil {
		return nil
	}
	return k.Keys[id]
}

type keyState struct {
	down      bool
	since     time.Time
	firedHold bool
	downAt    time.Time
	lastUp    time.Time
	pending   bool // 等第二次轻触，用来区分双击
	lastAct   string
	presence  bool      // 电容区：触点段是否仍在（段内 touched 不打断）
	nostateAt time.Time // 电容区：noState 从何时开始
}

var (
	statesMu sync.Mutex
	states   = map[string]*keyState{}
	seqBuf   []string
	seqAt    time.Time
	busy     int32
)

func stateFor(id string) *keyState {
	statesMu.Lock()
	defer statesMu.Unlock()
	state := states[id]
	if state == nil {
		state = &keyState{}
		states[id] = state
	}
	return state
}

func resetStates() {
	statesMu.Lock()
	states = map[string]*keyState{}
	seqBuf = nil
	statesMu.Unlock()
}

// heldFor 判断某个键在当前帧是否“按着”。
func heldFor(id string, snap keySnap, names map[string]string) bool {
	node := names[id]
	if node == "" {
		return false
	}
	state, ok := snap[node]
	if !ok {
		return false
	}
	if want, has := expectedValue[id]; has {
		return state == want
	}
	if strictIDs[id] && *flagFC1Strict {
		return isStrictPress(state)
	}
	return isPress(state)
}

var capLogOnce sync.Once

// capHeld 电容区的“按着”判定：以触点段为单位，段内循环不重开新的一次按压。
func capHeld(id string, state *keyState, snap keySnap, names map[string]string, now time.Time) bool {
	capLogOnce.Do(func() {
		logf("[键位] 电容区判定 cap-release=%dms：一次按压只触发一次", *flagCapRelease)
	})
	node := names[id]
	raw, ok := snap[node]
	if !ok {
		return state.presence
	}
	release := time.Duration(*flagCapRelease) * time.Millisecond
	if raw == "" || raw == "nostate" {
		if state.nostateAt.IsZero() {
			state.nostateAt = now
		}
		if release <= 0 || now.Sub(state.nostateAt) >= release {
			state.presence = false
		}
		return state.presence
	}
	state.nostateAt = time.Time{}
	// 段只能由设备自己升级出来的按下态开启，手蹭一下的 touched 不启动。
	if isStrictPress(raw) {
		state.presence = true
	}
	return state.presence
}

// handleTriggers 每个轮询周期调用一次。
func handleTriggers(km *kmFile, prev, cur keySnap, names map[string]string, now time.Time) {
	okDown := heldFor("ok", cur, names)

	for _, id := range engineIDs {
		node := names[id]
		if node == "" {
			continue
		}
		state := stateFor(id)
		held := heldFor(id, cur, names)
		if capIDs[id] && *flagCapRelease > 0 {
			held = capHeld(id, state, cur, names, now)
		}
		binding := km.binding(id)

		if held && !state.down {
			state.down = true
			state.since = now
			state.downAt = now
			state.firedHold = false
		}

		if held {
			threshold := holdThreshold(id, binding)
			if threshold <= 0 {
				// holdms<=0：按一下就走，不等松手（滑条 tick 属于这一类）
				if !state.firedHold {
					state.firedHold = true
					if action := holdAction(binding); action != "" {
						logf("[键位] %s 按下 → %s", id, action)
						dispatchAction(action)
					}
				}
				continue
			}
			if !state.firedHold && now.Sub(state.since) >= threshold {
				state.firedHold = true
				if action := holdAction(binding); action != "" {
					logf("[键位] %s 长按 %v → %s", id, threshold, action)
					dispatchAction(action)
				}
			}
		}

		if !held && state.down {
			state.down = false
			// 电容区只认“按住段触发一次”，段尾的时长含松手去抖，不再补轻触/双击。
			if capIDs[id] && *flagCapRelease > 0 {
				continue
			}
			duration := now.Sub(state.downAt)
			if state.firedHold || noShortIDs[id] {
				continue
			}
			threshold := holdThreshold(id, binding)
			isShort := threshold <= 0 || duration < threshold

			// 和弦：OK 一直按着时，VIEW 左/右的短按当音量键
			if isShort && okDown && (id == "viewleft" || id == "viewright") && duration <= chordGap+minHold {
				action := "volume.up"
				if id == "viewleft" {
					action = "volume.down"
				}
				logf("[键位] 和弦 OK+%s → %s", id, action)
				dispatchAction(action)
				continue
			}
			if isShort {
				handleShort(km, id, state, now, binding)
			}
		}
	}
}

// thresholdOverride 由 1.18.1 兼容参数（-view-hold / -ok-hold）填充，keymap 里显式配了就以 keymap 为准。
var thresholdOverride = map[string]time.Duration{}

func holdThreshold(id string, binding *kmBinding) time.Duration {
	if binding != nil {
		if binding.HoldMS <= 0 {
			return 0
		}
		threshold := time.Duration(binding.HoldMS) * time.Millisecond
		if threshold < minHold {
			threshold = minHold
		}
		return threshold
	}
	if threshold := thresholdOverride[id]; threshold > 0 {
		return threshold
	}
	return 0
}

func legacyHoldThreshold(binding *kmBinding) time.Duration {
	if *flagLong > 0 {
		return *flagLong
	}
	if binding == nil {
		return 0
	}
	if binding.HoldMS <= 0 {
		return 0
	}
	threshold := time.Duration(binding.HoldMS) * time.Millisecond
	if threshold < minHold {
		threshold = minHold
	}
	return threshold
}

func holdAction(binding *kmBinding) string {
	if binding == nil {
		return ""
	}
	if binding.Hold == "" || binding.Hold == "none" {
		return ""
	}
	return binding.Hold
}

// handleShort 处理轻触：双击优先，其次补发 short 动作，最后进入序列缓冲。
func handleShort(km *kmFile, id string, state *keyState, now time.Time, binding *kmBinding) {
	if state.pending && now.Sub(state.lastUp) <= doubleGap {
		state.pending = false
		if action := doubleAction(binding); action != "" {
			logf("[键位] %s 双击 → %s", id, action)
			dispatchAction(action)
		}
		state.lastUp = now
		return
	}

	state.pending = true
	state.lastUp = now

	if id == "viewleft" || id == "viewright" {
		code := "l"
		if id == "viewright" {
			code = "r"
		}
		if len(seqBuf) == 1 && now.Sub(seqAt) <= seqGap {
			full := strings.Join(append(seqBuf, code), "")
			seqBuf = nil
			if action, ok := km.Sequences[full]; ok && action != "" && action != "none" {
				logf("[键位] 序列 %s → %s", full, action)
				dispatchAction(action)
			}
			return
		}
		seqBuf = []string{code}
		seqAt = now
		return
	}

	if action := shortAction(binding); action != "" {
		logf("[键位] %s 轻触 → %s", id, action)
		dispatchAction(action)
	}
}

func shortAction(binding *kmBinding) string {
	if binding == nil || binding.Short == "" || binding.Short == "none" {
		return ""
	}
	return binding.Short
}

func doubleAction(binding *kmBinding) string {
	if binding == nil || binding.Double == "" || binding.Double == "none" {
		return ""
	}
	return binding.Double
}

// dispatchAction 单个动作入口，能力见 actions.go。
func dispatchAction(action string) {
	action = strings.TrimSpace(action)
	switch {
	case action == "" || action == "none":
		return
	case strings.HasPrefix(action, "scene."):
		runScene(strings.TrimPrefix(action, "scene."))
	case strings.HasPrefix(action, "exec:"):
		runCommandString(strings.TrimPrefix(action, "exec:"))
	default:
		if err := simpleAction(action); err != nil {
			logf("[键位] 动作 %s 失败: %v", action, err)
		}
	}
}

// runScene 顺序执行一组动作，动作之间留 sceneGap 让 ECU / 播放器跟上。
func runScene(name string) {
	km := currentConfig().loaded
	if km == nil {
		logf("[场景] 配置未加载，忽略 %s", name)
		return
	}
	scene := km.Scenes[name]
	if scene == nil || len(scene.Actions) == 0 {
		logf("[场景] %s 不存在或为空", name)
		return
	}
	if !atomic.CompareAndSwapInt32(&busy, 0, 1) {
		logf("[场景] 上一次场景/切换还没结束，忽略 %s", name)
		return
	}
	go func() {
		defer atomic.StoreInt32(&busy, 0)
		logf("[场景] %s（%s）开始，共 %d 步", name, scene.Label, len(scene.Actions))
		for i, action := range scene.Actions {
			if i > 0 {
				time.Sleep(sceneGap)
			}
			if err := simpleAction(action); err != nil {
				logf("[场景] %s 第 %d 步 %s 失败: %v", name, i+1, action, err)
				continue
			}
			logf("[场景] %s 第 %d 步 %s 完成", name, i+1, action)
		}
		logf("[场景] %s 结束", name)
	}()
}
