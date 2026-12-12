package bench.sysmon;

import de.vw.mib.event.TouchEvent;
import de.vw.mib.graphics.Color;
import de.vw.mib.graphics.Color4b;
import de.vw.mib.graphics.Insets;
import de.vw.mib.graphics.font.FontAttribs;
import de.vw.mib.graphics.image.BufferImage;
import de.vw.mib.graphics.image.ExifInfo;
import de.vw.mib.graphics.image.ImageInfo;
import de.vw.mib.graphics.image.ImageLoadingListener;
import de.vw.mib.graphics.image.ImageManager;
import de.vw.mib.widgets.Container;
import de.vw.mib.widgets.DynamicImage;
import de.vw.mib.widgets.TextArea;
import de.vw.mib.widgets.View;
import de.vw.mib.widgets.controller.DefaultViewController;
import de.vw.mib.widgets.controller.WidgetController;
import de.vw.mib.widgets.models.WidgetModel;
import de.vw.mib.widgets.params.DynamicImageParams;
import de.vw.mib.widgets.params.TextAreaParams;
import de.vw.mib.widgets.params.ViewParams;
import de.vw.mib.widgets.params.WidgetParams;
import de.vw.mib.widgets.ui.DynamicImageUI;
import de.vw.mib.widgets.ui.TextAreaUI;
import de.vw.mib.widgets.ui.ViewUI;
import de.vw.mib.widgets.ui.WidgetUI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import org.dsi.ifc.global.ResourceLocator;

/**
 * Floating system-resource card drawn with original HMI widgets.
 *
 * The card is appended to the Screen root, so it stays in front of every HMI
 * view and of the Android/smartlink surface. It consumes touches only inside
 * its own bounds, can be dragged anywhere, and expands into a detail panel
 * when tapped.
 */
final class Overlay {
    private static final String FONT = "VWTextCarUI-Regular.ttf";

    private static final int CARD_W = 432;
    private static final int CARD_H = 160;
    private static final int CARD_MARGIN = 16;
    private static final int CARD_TOP = 76;
    private static final int DETAIL_W = 900;
    private static final int DETAIL_H = 440;
    private static final int BAR_W = 200;

    // Translucent "glass" panels: the HMI blends the background colour with
    // what is behind the view (map/photo/Android surface), so the card keeps
    // the page context visible while the text stays readable.
    private static final Color CARD_BG = rgba(8, 12, 18, 224);
    private static final Color DETAIL_BG = rgba(8, 12, 18, 248);
    private static final Color TRACK = rgb(30, 41, 59);
    private static final Color GREEN = rgb(74, 222, 128);
    private static final Color AMBER = rgb(251, 191, 36);
    private static final Color RED = rgb(248, 113, 113);
    private static final Color WHITE = rgb(226, 232, 240);
    private static final Color MUTED = rgb(148, 163, 184);
    private static final Color FAINT = rgb(100, 116, 139);
    private static final Color ACCENT = rgb(96, 165, 250);

    private static volatile Container screen;
    private static volatile View card;
    private static volatile View detail;
    private static volatile boolean detailOpen;
    private static volatile boolean running;
    private static volatile boolean wantVisible = true;
    private static volatile Path home;
    private static volatile int cardX = -1;
    private static volatile int cardY = -1;
    private static volatile long monitorGen;
    private static Thread monitor;
    private static volatile long lastStamp;
    private static volatile int tapSlop = 30;

    // compact card widgets
    private static TextArea cardHint;
    private static TextArea cvCpu;
    private static TextArea cvMem;
    private static TextArea cvDisk;
    private static TextArea cbCpu;
    private static TextArea cbMem;
    private static TextArea cbDisk;

    // detail widgets
    private static TextArea dBigCpu;
    private static TextArea dCpuMeta;
    private static TextArea dCores1;
    private static TextArea dCores2;
    private static TextArea dLoad;
    private static TextArea dUptime;
    private static TextArea dBigMem;
    private static TextArea dMemMeta;
    private static TextArea dMemExtra;
    private static TextArea dMemBar;
    private static TextArea[] dDiskName;
    private static TextArea[] dDiskTrack;
    private static TextArea[] dDiskBar;
    private static TextArea[] dDiskValue;
    private static TextArea dFooter;

    private Overlay() {}

    static synchronized void start(Path pluginHome) {
        if (pluginHome != null) home = pluginHome;
        running = true;
        wantVisible = true;
        loadTapConfig();
        loadPos();
        preloadPanels();
        ensureAttached();
        startMonitor();
        SysMonAgent.log("OVERLAY start pos=" + cardX + "," + cardY);
    }

    /** Optional hmi/tap.conf with SLOP=<px> to widen the tap tolerance. */
    private static void loadTapConfig() {
        try {
            if (home == null) return;
            Path file = home.resolve("tap.conf");
            if (!Files.isRegularFile(file)) return;
            for (String raw : new String(Files.readAllBytes(file), StandardCharsets.UTF_8).split("\n")) {
                String line = raw.trim();
                if (!line.startsWith("SLOP=")) continue;
                int value = Integer.parseInt(line.substring(5).trim());
                tapSlop = clamp(value, 12, 80);
            }
        } catch (Exception ignored) {
        }
        SysMonAgent.log("TAP slop=" + tapSlop);
    }

    /** Warm the dynamic-image cache so the rounded panels appear at once. */
    private static void preloadPanels() {
        try {
            ImageManager images = SysMonAgent.service(ImageManager.class);
            ImageLoadingListener listener = new ImageLoadingListener() {
                public void imageInfoAvailable(ResourceLocator resource, ImageInfo info) { }
                public void imageInfoError(ResourceLocator resource, Exception error) { }
                public void exifInfoAvailable(ResourceLocator resource, int id, int[] tags, ExifInfo info) { }
                public void exifInfoError(ResourceLocator resource, int id, int[] tags, Exception error) { }
                public void imageLoadingProgress(ResourceLocator resource, int percent) { }
                public void imageAvailable(ResourceLocator resource, BufferImage image) { }
                public void imageError(ResourceLocator resource, Exception error) { }
                public void thumbnailImageAvailable(ResourceLocator resource, BufferImage image) { }
                public void thumbnailImageError(ResourceLocator resource, Exception error) { }
            };
            for (String file : new String[] { "card-bg.png", "detail-bg.png" }) {
                if (home == null) return;
                Path path = home.resolve(file);
                if (!Files.isRegularFile(path)) continue;
                images.getImageFromResource(new ResourceLocator(path.toUri().toASCIIString()), listener, false);
            }
            SysMonAgent.log("PANEL preload");
        } catch (Throwable error) {
            SysMonAgent.log("PANEL preload failed " + error);
        }
    }

    /** Some HMI builds paint the panel before the async image arrives. */
    private static void repaintSoon(final View view) {
        for (long delay : new long[] { 300L, 1000L }) {
            SysMonAgent.laterAfter(() -> {
                if (view.is_activated()) {
                    view.invalidate();
                    view.repaint();
                }
            }, delay);
        }
    }

    static boolean isShowing() {
        Container root = screen;
        View current = card;
        return root != null && current != null && isChild(root, current);
    }

    static synchronized void show() {
        running = true;
        wantVisible = true;
        ensureAttached();
    }

    static synchronized void hide() {
        wantVisible = false;
        closeDetail();
        View current = card;
        card = null;
        if (current != null) remove(current);
        SysMonAgent.log("OVERLAY hidden");
    }

    static synchronized void stop() {
        running = false;
        monitorGen++;
        hide();
        screen = null;
        monitor = null;
        SysMonAgent.log("MONITOR stopped");
    }

    static synchronized void toggle() {
        if (isShowing()) hide();
        else show();
    }

    static synchronized void ensureAttached() {
        if (!wantVisible) return;
        Container root = screen();
        if (root == null || !root.is_visible()) return;
        screen = root;
        if (card != null && isChild(root, card)) return;
        card = null;
        if (cardX < 0) loadPos();
        int width = root.get_width();
        int height = root.get_height();
        if (width <= 0 || height <= 0) return;
        int x = cardX >= 0 ? clamp(cardX, 0, width - CARD_W) : width - CARD_W - CARD_MARGIN;
        int y = cardY >= 0 ? clamp(cardY, 0, height - CARD_H) : CARD_TOP;
        cardX = x;
        cardY = y;
        View built = buildCard(x, y);
        append(built);
        card = built;
        repaintSoon(built);
        SysMonAgent.log("OVERLAY card at " + x + "," + y + " screen=" + width + "x" + height);
    }

    private static void startMonitor() {
        // A plugin re-enable runs cleanup.sh (stop) and then run.sh (start) in
        // the same JVM. The old thread is gone but the field is still set, so a
        // plain "monitor != null" guard would silently keep the UI frozen at
        // the last sample. Use a generation counter and always spawn a fresh
        // loop; the previous one exits as soon as the generation changes.
        final long generation = ++monitorGen;
        monitor = new Thread(() -> {
            int tick = 0;
            while (running && monitorGen == generation) {
                try {
                    Thread.sleep(1000);
                } catch (InterruptedException interrupted) {
                    return;
                }
                if (!running || monitorGen != generation) return;
                tick++;
                try {
                    Stats stats = Stats.read();
                    if (stats != null && stats.ts > 0) {
                        final Stats snapshot = stats;
                        if (stats.ts != lastStamp) {
                            lastStamp = stats.ts;
                            SysMonAgent.later(() -> apply(snapshot));
                        } else if (tick % 5 == 0) {
                            // Keep the stale indicator honest even when the
                            // collector has stopped updating the file.
                            SysMonAgent.later(() -> apply(snapshot));
                        }
                    }
                    if (tick % 5 == 0) SysMonAgent.later(Overlay::ensureAttached);
                } catch (Throwable error) {
                    SysMonAgent.log("MONITOR_ERROR " + error);
                }
            }
        }, "BenchSysMon-Monitor");
        monitor.setDaemon(true);
        monitor.start();
        SysMonAgent.log("MONITOR start gen=" + generation);
    }

    // ---------------------------------------------------------------- compact

    private static View buildCard(int x, int y) {
        ViewParams params = geometry(new ViewParams(), x, y, CARD_W, CARD_H);
        params.backgroundType = 1;
        params.colorBackground = CARD_BG;
        params.opaque = false;
        params.covering = false;
        params.touchForwardingMode = 0;
        View view = new View();
        view.init((WidgetParams) params, "BenchSysMon.Card", -1);
        view.setUI((WidgetUI) new ViewUI());
        view.setController((WidgetController) new CardController());

        DynamicImage background = panel("card-bg.png", CARD_W, CARD_H);
        List<WidgetModel> children = new ArrayList<>();
        if (background != null) {
            // The rounded, translucent panel is a PNG; the View itself stays
            // background-free so the corners are really transparent.
            view.set_backgroundType(0);
            view.set_colorBackground(rgba(0, 0, 0, 0));
            children.add((WidgetModel) background);
        }
        children.add(text("Title", "系统监控", 16, 10, 200, 24, 15, WHITE));
        cardHint = text("Hint", "轻触展开 ›  长按拖动", 196, 12, 220, 20, 11, FAINT);
        children.add(cardHint);

        children.add(text("CpuLabel", "CPU", 16, 44, 64, 24, 14, MUTED));
        children.add(bar("CpuTrack", 86, 56, BAR_W, 6, TRACK));
        TextArea cpuBar = bar("CpuFill", 86, 56, 0, 6, GREEN);
        children.add(cpuBar);
        cvCpu = text("CpuValue", "--", 296, 44, 124, 24, 13, WHITE);
        cvCpu.set_alignmentHorizontal(2);
        children.add(cvCpu);

        children.add(text("MemLabel", "内存", 16, 84, 64, 24, 14, MUTED));
        children.add(bar("MemTrack", 86, 96, BAR_W, 6, TRACK));
        TextArea memBar = bar("MemFill", 86, 96, 0, 6, GREEN);
        children.add(memBar);
        cvMem = text("MemValue", "--", 296, 84, 124, 24, 13, WHITE);
        cvMem.set_alignmentHorizontal(2);
        children.add(cvMem);

        children.add(text("DiskLabel", "存储", 16, 124, 64, 24, 14, MUTED));
        children.add(bar("DiskTrack", 86, 136, BAR_W, 6, TRACK));
        TextArea diskBar = bar("DiskFill", 86, 136, 0, 6, GREEN);
        children.add(diskBar);
        cvDisk = text("DiskValue", "--", 296, 124, 124, 24, 13, WHITE);
        cvDisk.set_alignmentHorizontal(2);
        children.add(cvDisk);
        cbCpu = cpuBar;
        cbMem = memBar;
        cbDisk = diskBar;

        view.setChildren(children.toArray(new WidgetModel[0]));
        return view;
    }

    private static final class CardController extends DefaultViewController {
        // A finger tap on the car panel is never perfectly still: allow a
        // 28 px slop and judge "tap vs drag" by press->release distance, not
        // by intermediate DRAG events (the HMI also emits an initial jump).
        private static final long TAP_DEBOUNCE_MS = 280;
        private static final long JUMP_GUARD_MS = 60;

        private int pressX;
        private int pressY;
        private int baseX;
        private int baseY;
        private long pressAt;
        private boolean pressed;
        private boolean moved;
        private long lastMove;
        private long lastToggle;

        @Override
        public boolean consumeTouchEvent(TouchEvent event) {
            try {
                super.consumeTouchEvent(event);
            } catch (Throwable ignored) {
            }
            if (event == null) return true;
            int type = event.getType();
            long now = System.currentTimeMillis();
            if (type == TouchEvent.PRESS) {
                pressX = event.getX();
                pressY = event.getY();
                baseX = card == null ? 0 : card.get_x();
                baseY = card == null ? 0 : card.get_y();
                pressAt = now;
                pressed = true;
                moved = false;
                SysMonAgent.log("TOUCH press x=" + pressX + " y=" + pressY + " slop=" + tapSlop);
            } else if (type == TouchEvent.DRAG) {
                if (!pressed || now - pressAt < JUMP_GUARD_MS) return true;
                int dx = event.getX() - pressX;
                int dy = event.getY() - pressY;
                if (!moved && dx * dx + dy * dy > tapSlop * tapSlop) {
                    moved = true;
                    SysMonAgent.log("TOUCH drag dx=" + dx + " dy=" + dy);
                }
                if (moved && now - lastMove > 40) {
                    lastMove = now;
                    final int targetX = baseX + dx;
                    final int targetY = baseY + dy;
                    SysMonAgent.later(() -> moveCard(targetX, targetY));
                }
            } else if (type == TouchEvent.RELEASE) {
                if (!pressed) return true;
                pressed = false;
                int dx = event.getX() - pressX;
                int dy = event.getY() - pressY;
                boolean tap = dx * dx + dy * dy <= tapSlop * tapSlop;
                SysMonAgent.log("TAP " + (tap ? "tap" : "drag")
                        + " dx=" + dx + " dy=" + dy + " dt=" + (now - pressAt)
                        + " moved=" + moved + " x=" + event.getX() + " y=" + event.getY());
                if (tap) {
                    // A sloppy tap may have moved the card before coming back;
                    // restore it so repeated taps do not drift the widget.
                    if (moved) SysMonAgent.later(() -> moveCard(baseX, baseY));
                    toggleOnce(now);
                } else if (!moved) {
                    // Some HMI input paths report only press/release with the
                    // new position and no DRAG events; finish the drag here.
                    final int targetX = baseX + dx;
                    final int targetY = baseY + dy;
                    SysMonAgent.later(() -> {
                        moveCard(targetX, targetY);
                        savePos();
                    });
                } else {
                    SysMonAgent.later(Overlay::savePos);
                }
            } else if (type == TouchEvent.CLICK) {
                // Some input paths report a recognized click instead of a
                // press/release pair; treat it as a tap as well.
                SysMonAgent.log("TAP click x=" + event.getX() + " y=" + event.getY());
                toggleOnce(now);
            }
            return true;
        }

        private void toggleOnce(long now) {
            if (now - lastToggle < TAP_DEBOUNCE_MS) return;
            lastToggle = now;
            SysMonAgent.later(Overlay::toggleDetail);
        }
    }

    /**
     * Tapping anywhere on the detail panel closes it. The car HMI reports a
     * tap either as press+release or as a CLICK, depending on its gesture
     * recognition, so both paths close; the log records which one arrived.
     */
    private static final class DetailController extends DefaultViewController {
        private static final long CLOSE_DEBOUNCE_MS = 250;
        private long lastClose;

        @Override
        public boolean consumeTouchEvent(TouchEvent event) {
            try {
                super.consumeTouchEvent(event);
            } catch (Throwable ignored) {
            }
            if (event == null) return true;
            int type = event.getType();
            if (type == TouchEvent.PRESS) {
                SysMonAgent.log("TOUCH press(detail) x=" + event.getX() + " y=" + event.getY());
            } else if (type == TouchEvent.RELEASE) {
                SysMonAgent.log("TAP close-release x=" + event.getX() + " y=" + event.getY());
                closeOnce();
            } else if (type == TouchEvent.CLICK) {
                SysMonAgent.log("TAP close-click x=" + event.getX() + " y=" + event.getY());
                closeOnce();
            }
            return true;
        }

        private void closeOnce() {
            long now = System.currentTimeMillis();
            if (now - lastClose < CLOSE_DEBOUNCE_MS) return;
            lastClose = now;
            SysMonAgent.later(Overlay::closeDetail);
        }
    }

    private static void moveCard(int x, int y) {
        View current = card;
        Container root = screen;
        if (current == null || root == null) return;
        int width = root.get_width() <= 0 ? 1560 : root.get_width();
        int height = root.get_height() <= 0 ? 700 : root.get_height();
        int clampedX = clamp(x, 0, width - CARD_W);
        int clampedY = clamp(y, 0, height - CARD_H);
        if (clampedX == current.get_x() && clampedY == current.get_y()) return;
        current.set_x(clampedX);
        current.set_y(clampedY);
        cardX = clampedX;
        cardY = clampedY;
        current.invalidate();
        current.repaint();
    }

    private static void loadPos() {
        try {
            if (home == null) return;
            Path file = home.resolve("pos.txt");
            if (!Files.isRegularFile(file)) return;
            String[] parts = new String(Files.readAllBytes(file), StandardCharsets.UTF_8).trim().split("\\s+");
            if (parts.length == 2) {
                cardX = Integer.parseInt(parts[0]);
                cardY = Integer.parseInt(parts[1]);
            }
        } catch (Exception ignored) {
        }
    }

    private static void savePos() {
        try {
            if (home == null) return;
            int x = card == null ? -1 : card.get_x();
            int y = card == null ? -1 : card.get_y();
            if (x < 0 || y < 0) return;
            Path file = home.resolve("pos.txt");
            Path tmp = home.resolve("pos.txt.tmp");
            Files.write(tmp, (x + " " + y + "\n").getBytes(StandardCharsets.UTF_8));
            Files.move(tmp, file, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (Exception ignored) {
        }
    }

    // ----------------------------------------------------------------- detail

    private static void toggleDetail() {
        if (detailOpen) closeDetail();
        else openDetail();
    }

    private static void openDetail() {
        Container root = screen();
        if (root == null || !root.is_visible()) return;
        screen = root;
        if (detail != null) return;
        int width = root.get_width();
        int height = root.get_height();
        int x = Math.max(0, (width - DETAIL_W) / 2);
        int y = Math.max(0, (height - DETAIL_H) / 2);
        View built = buildDetail(x, y);
        append(built);
        detail = built;
        detailOpen = true;
        repaintSoon(built);
        if (card != null) card.set_visible(false);
        SysMonAgent.log("DETAIL open at " + x + "," + y);
        // Repaint with the freshest sample instead of waiting for the next tick.
        Stats stats = Stats.read();
        if (stats != null) apply(stats);
    }

    private static void closeDetail() {
        View current = detail;
        detail = null;
        detailOpen = false;
        if (current != null) {
            SysMonAgent.log("DETAIL close");
            remove(current);
        }
        if (card != null) {
            card.set_visible(true);
            card.invalidate();
            card.repaint();
        }
    }

    private static View buildDetail(int x, int y) {
        ViewParams params = geometry(new ViewParams(), x, y, DETAIL_W, DETAIL_H);
        params.backgroundType = 1;
        params.colorBackground = DETAIL_BG;
        params.opaque = false;
        params.covering = false;
        params.touchForwardingMode = 0;
        View view = new View();
        view.init((WidgetParams) params, "BenchSysMon.Detail", -1);
        view.setUI((WidgetUI) new ViewUI());
        view.setController(new DetailController());

        DynamicImage background = panel("detail-bg.png", DETAIL_W, DETAIL_H);
        List<WidgetModel> children = new ArrayList<>();
        if (background != null) {
            view.set_backgroundType(0);
            view.set_colorBackground(rgba(0, 0, 0, 0));
            children.add((WidgetModel) background);
        }
        children.add(text("DTitle", "系统资源详情", 26, 16, 360, 32, 20, WHITE));
        children.add(text("DHint", "轻触任意位置收起", 700, 22, 174, 22, 12, FAINT));
        children.add(bar("DLine", 26, 56, 848, 2, TRACK));

        children.add(text("DCpuLabel", "CPU 总占用", 26, 64, 200, 22, 13, MUTED));
        dBigCpu = text("DCpuValue", "--", 26, 84, 220, 52, 40, WHITE);
        children.add(dBigCpu);
        dCpuMeta = text("DCpuMeta", "", 26, 140, 430, 22, 13, MUTED);
        children.add(dCpuMeta);
        children.add(text("DCoresLabel", "各核占用", 26, 172, 200, 20, 12, MUTED));
        dCores1 = text("DCores1", "", 26, 196, 400, 20, 12, WHITE);
        children.add(dCores1);
        dCores2 = text("DCores2", "", 26, 218, 400, 20, 12, WHITE);
        children.add(dCores2);
        dLoad = text("DLoad", "", 26, 252, 400, 20, 13, MUTED);
        children.add(dLoad);
        dUptime = text("DUptime", "", 26, 276, 400, 20, 13, MUTED);
        children.add(dUptime);

        children.add(text("DMemLabel", "内存", 470, 64, 200, 22, 13, MUTED));
        dBigMem = text("DMemValue", "--", 470, 84, 220, 52, 40, WHITE);
        children.add(dBigMem);
        dMemMeta = text("DMemMeta", "", 470, 140, 406, 22, 13, MUTED);
        children.add(dMemMeta);
        children.add(bar("DMemTrack", 470, 168, 406, 8, TRACK));
        dMemBar = bar("DMemFill", 470, 168, 0, 8, GREEN);
        children.add(dMemBar);
        dMemExtra = text("DMemExtra", "", 470, 184, 406, 22, 12, FAINT);
        children.add(dMemExtra);

        children.add(text("DDiskLabel", "存储", 470, 216, 200, 20, 13, MUTED));
        dDiskName = new TextArea[4];
        dDiskTrack = new TextArea[4];
        dDiskBar = new TextArea[4];
        dDiskValue = new TextArea[4];
        for (int i = 0; i < 4; i++) {
            int rowY = 242 + i * 34;
            dDiskName[i] = text("DDiskName" + i, "", 470, rowY, 108, 22, 13, WHITE);
            children.add(dDiskName[i]);
            dDiskTrack[i] = bar("DDiskTrack" + i, 586, rowY + 7, 150, 6, TRACK);
            children.add(dDiskTrack[i]);
            dDiskBar[i] = bar("DDiskFill" + i, 586, rowY + 7, 0, 6, GREEN);
            children.add(dDiskBar[i]);
            dDiskValue[i] = text("DDiskValue" + i, "", 744, rowY, 132, 22, 12, MUTED);
            dDiskValue[i].set_alignmentHorizontal(2);
            children.add(dDiskValue[i]);
        }

        dFooter = text("DFooter", "每 1 秒采样 · /proc/stat · /proc/meminfo · df -k", 26, 400, 848, 20, 11, FAINT);
        children.add(dFooter);

        view.setChildren(children.toArray(new WidgetModel[0]));
        return view;
    }

    // ------------------------------------------------------------ data update

    private static void apply(Stats stats) {
        if (stats == null) return;
        boolean stale = stats.stale(System.currentTimeMillis());
        if (cardHint != null) {
            setText(cardHint, stale ? "采集已停止" : "轻触展开 ›  长按拖动");
            cardHint.set_colorForeground(stale ? RED : FAINT);
        }
        Stats.Disk root = stats.rootDisk();

        if (card != null) {
            String freq = frequency(stats);
            setText(cvCpu, percent(stats.cpu) + (freq == null ? "" : " · " + freq));
            setText(cvMem, stats.usedPercent() + "% · " + gb(stats.usedKb()) + "/" + gb(stats.memTotalKb) + "G");
            String diskText = root == null ? "--" : root.percent() + "% · " + gb(root.usedKb) + "/" + gb(root.totalKb) + "G";
            setText(cvDisk, diskText);
            fill(cbCpu, stats.cpu);
            fill(cbMem, stats.usedPercent());
            fill(cbDisk, root == null ? 0 : root.percent());
        }

        if (detail != null) {
            setText(dBigCpu, percent(stats.cpu));
            String freq = frequency(stats);
            StringBuilder meta = new StringBuilder(stats.cores + " 核");
            if (freq != null) meta.append(" · ").append(freq);
            if (stats.tempC > 0) meta.append(" · ").append(stats.tempC).append(" °C");
            if (!stats.governor.isEmpty()) meta.append(" · ").append(stats.governor);
            setText(dCpuMeta, meta.toString());
            setText(dCores1, coresLine(stats, 0));
            setText(dCores2, coresLine(stats, 4));
            setText(dLoad, "负载 " + f1(stats.load1) + " / " + f1(stats.load5) + " / " + f1(stats.load15));
            setText(dUptime, "进程 " + stats.procs + " · 运行 " + uptime(stats.uptimeSec));
            setText(dBigMem, stats.usedPercent() + "%");
            setText(dMemMeta, "已用 " + gb(stats.usedKb()) + " GB / " + gb(stats.memTotalKb) + " GB · 可用 " + gb(stats.memAvailKb) + " GB");
            String swap = stats.swapTotalKb <= 0 ? "Swap 未启用"
                    : "Swap " + gb(stats.swapTotalKb - stats.swapFreeKb) + "/" + gb(stats.swapTotalKb) + " GB";
            setText(dMemExtra, "缓存/缓冲 " + gb(stats.cacheKb()) + " GB · " + swap);
            detailFill(dMemBar, stats.usedPercent(), 406);
            fillDisks(stats);
            setText(dFooter, (stale ? "采集已停止（数据过期） · " : "每 1 秒采样 · ")
                    + "/proc/stat · /proc/meminfo · df -k");
            if (dFooter != null) dFooter.set_colorForeground(stale ? RED : FAINT);
        }

        if (card != null) {
            card.invalidate();
            card.repaint();
        }
        if (detail != null) {
            detail.invalidate();
            detail.repaint();
        }
    }

    private static void fillDisks(Stats stats) {
        List<Stats.Disk> order = new ArrayList<>();
        for (String mount : new String[] { "/", "/data", "/lge/app_rw", "/nav", "/vw", "/log_data" }) {
            for (Stats.Disk disk : stats.disks) {
                if (disk.mount.equals(mount) && !order.contains(disk)) {
                    order.add(disk);
                    break;
                }
            }
        }
        for (Stats.Disk disk : stats.disks) {
            if (order.size() >= 4) break;
            if (!order.contains(disk)) order.add(disk);
        }
        for (int i = 0; i < 4; i++) {
            Stats.Disk disk = i < order.size() ? order.get(i) : null;
            if (disk == null) {
                setText(dDiskName[i], "");
                setText(dDiskValue[i], "");
                if (dDiskTrack[i] != null && dDiskTrack[i].get_width() != 0) dDiskTrack[i].set_width(0);
                detailFill(dDiskBar[i], 0, 0);
                continue;
            }
            setText(dDiskName[i], disk.mount);
            setText(dDiskValue[i], disk.percent() + "%  " + gb(disk.usedKb) + "/" + gb(disk.totalKb) + "G");
            if (dDiskTrack[i] != null && dDiskTrack[i].get_width() != 150) dDiskTrack[i].set_width(150);
            detailFill(dDiskBar[i], disk.percent(), 150);
        }
    }

    private static void detailFill(TextArea bar, int pct, int width) {
        if (bar == null) return;
        int pixels = clamp((int) Math.round(pct / 100.0 * width), 0, width);
        if (bar.get_width() != pixels) bar.set_width(pixels);
        bar.set_colorBackground(severity(pct));
    }

    private static String coresLine(Stats stats, int start) {
        StringBuilder out = new StringBuilder();
        int end = Math.min(stats.cores, start + 4);
        for (int i = start; i < end; i++) {
            if (out.length() > 0) out.append("   ");
            out.append(String.format(Locale.ROOT, "核%d %3d%%", i, Math.round(stats.core(i))));
        }
        return out.toString();
    }

    private static String frequency(Stats stats) {
        if (stats.freqMhz > 0) return String.format(Locale.ROOT, "%.2f GHz", stats.freqMhz / 1000.0);
        return null;
    }

    private static String percent(double value) {
        return Math.round(value) + "%";
    }

    private static String f1(double value) {
        return String.format(Locale.ROOT, "%.2f", value);
    }

    private static String gb(long kb) {
        double g = kb / 1048576.0;
        if (g >= 100) return String.format(Locale.ROOT, "%.0f", g);
        return String.format(Locale.ROOT, "%.1f", g);
    }

    private static String uptime(long seconds) {
        long days = seconds / 86400;
        long hours = (seconds % 86400) / 3600;
        long minutes = (seconds % 3600) / 60;
        if (days > 0) return days + " 天 " + hours + " 小时";
        if (hours > 0) return hours + " 小时 " + minutes + " 分";
        return minutes + " 分钟";
    }

    private static void fill(TextArea bar, double pct) {
        if (bar == null) return;
        int pixels = clamp((int) Math.round(pct / 100.0 * BAR_W), 0, BAR_W);
        if (bar.get_width() != pixels) bar.set_width(pixels);
        bar.set_colorBackground(severity((int) Math.round(pct)));
    }

    private static Color severity(int pct) {
        if (pct >= 85) return RED;
        if (pct >= 60) return AMBER;
        return GREEN;
    }

    private static void setText(TextArea area, String value) {
        if (area == null) return;
        String text = value == null ? "" : value;
        if (!text.equals(area.get_text())) area.set_text(text);
    }

    // ---------------------------------------------------------------- helpers

    /**
     * Rounded, translucent panel image loaded from the plugin directory.
     * Returns null when the file is missing so the caller keeps the plain
     * rectangular View background as a fallback.
     */
    private static DynamicImage panel(String file, int width, int height) {
        if (home == null) return null;
        Path path = home.resolve(file);
        if (!Files.isRegularFile(path)) return null;
        DynamicImageParams params = geometry(new DynamicImageParams(), 0, 0, width, height);
        params.imageResource = new ResourceLocator(path.toUri().toASCIIString());
        params.colorDefault = rgba(0, 0, 0, 0);
        params.colorForeground = rgba(0, 0, 0, 0);
        params.colorError = rgba(0, 0, 0, 0);
        params.thumbnail = false;
        params.useExifOrientation = false;
        params.prescaleResource = false;
        DynamicImage image = new DynamicImage();
        image.init((WidgetParams) params, "BenchSysMon." + file, -1);
        image.setUI((WidgetUI) new DynamicImageUI());
        return image;
    }

    private static TextArea text(String name, String value, int x, int y, int width, int height, int size, Color color) {        TextAreaParams params = geometry(new TextAreaParams(), x, y, width, height);
        params.font = new FontAttribs(FONT, size);
        params.colorBackground = rgba(0, 0, 0, 0);
        params.colorForeground = color;
        params.text = value == null ? "" : value;
        params.alignmentVertical = 1;
        params.visualLineCount = 1;
        params.padding = new Insets(0, 0, 0, 0);
        TextArea area = new TextArea();
        area.init((WidgetParams) params, "BenchSysMon." + name, -1);
        area.setUI((WidgetUI) new TextAreaUI());
        return area;
    }

    private static TextArea bar(String name, int x, int y, int width, int height, Color color) {
        TextAreaParams params = geometry(new TextAreaParams(), x, y, width, height);
        params.font = new FontAttribs(FONT, Math.max(6, height - 2));
        params.colorBackground = color;
        params.colorForeground = color;
        // A non-empty, same-colour glyph keeps the TextDrawable happy while
        // leaving only the widget background visible.
        params.text = ".";
        params.visualLineCount = 1;
        params.padding = new Insets(0, 0, 0, 0);
        TextArea area = new TextArea();
        area.init((WidgetParams) params, "BenchSysMon." + name, -1);
        area.setUI((WidgetUI) new TextAreaUI());
        return area;
    }

    private static <T extends WidgetParams> T geometry(T params, int x, int y, int width, int height) {
        params.x = x;
        params.y = y;
        params.width = width;
        params.height = height;
        params.visible = true;
        params.enabled = true;
        params.availableInVariant = true;
        params.layoutable = false;
        params.alpha = 255;
        return params;
    }

    private static void append(View view) {
        Container root = screen;
        if (root == null) throw new IllegalStateException("HMI screen is not ready");
        WidgetModel[] current = root.getChildren();
        WidgetModel[] next = Arrays.copyOf(current, current.length + 1);
        next[current.length] = view;
        root.setChildren(next);
        view.init();
        view.activate();
        root.invalidate();
        view.repaint();
    }

    private static void remove(View view) {
        try {
            if (view.is_activated()) view.deActivate();
        } catch (Throwable ignored) {
        }
        Container root = screen;
        if (root != null) {
            try {
                List<WidgetModel> keep = new ArrayList<>();
                for (WidgetModel child : root.getChildren()) if (child != view) keep.add(child);
                root.setChildren(keep.toArray(new WidgetModel[0]));
                root.invalidate();
                root.repaint();
            } catch (Throwable ignored) {
            }
        }
        try {
            view.deInit();
        } catch (Throwable ignored) {
        }
    }

    private static boolean isChild(Container parent, View view) {
        WidgetModel[] children = parent.getChildren();
        if (children == null) return false;
        for (WidgetModel child : children) if (child == view) return true;
        return false;
    }

    static Container screen() {
        return SysMonAgent.screen();
    }

    private static int clamp(int value, int min, int max) {
        if (max < min) return min;
        if (value < min) return min;
        if (value > max) return max;
        return value;
    }

    private static Color rgb(int r, int g, int b) {
        return new Color(new Color4b(r, g, b, 255));
    }

    private static Color rgba(int r, int g, int b, int a) {
        return new Color(new Color4b(r, g, b, a));
    }
}
