package bench.sysmon;

import de.vw.mib.app.framework.AppDefinition;
import de.vw.mib.app.framework.assembly.CioFilterData;
import de.vw.mib.cio.CioActionParameters;
import de.vw.mib.cio.CioDictionary;
import de.vw.mib.cio.CioExecutor;
import de.vw.mib.cio.CioIntent;
import de.vw.mib.cio.ContentInformationObject;
import de.vw.mib.cio.app.framework.AppFrameworkCioFactory;
import de.vw.mib.configuration.ConfigurationManager;
import de.vw.mib.desktop.DesktopManager;
import de.vw.mib.desktop.internal.DesktopManagerImpl;
import de.vw.mib.event.dispatcher.FrameworkEventDispatcher;
import de.vw.mib.timer.Invoker;
import de.vw.mib.widgets.Container;
import de.vw.mib.widgets.models.WidgetModel;
import de.vw.mib.widgets.internal.ServiceManager;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;

/**
 * Floating system monitor for the ICAS3 / MIB3 HMI.
 *
 * Attaches to the running HMI JVM, registers a "系统监控" entry in the original
 * app grid and floats a small CPU/memory/storage card on the Screen root. The
 * card can be dragged, expands on tap and reads its numbers from a file
 * written by the plugin daemon (see hmi/collect.sh), so it works while the HMI
 * itself has no permission to read /proc.
 */
public final class SysMonAgent {
    private static final String ACTION = "MenuAction";
    private static final String USAGE = "GridMenuAction";
    private static final String CIO_NAME = "BenchSysMonAction";
    private static final String APP = "BenchSysMon";
    private static final String TITLE = "系统监控";
    private static final String INTENT = APP + "Toggle";
    private static final AppDefinition DEFINITION = new AppDefinition.EmptyAppDefinition() {
        public String getAppName() { return APP; }
        public String getAppInstanceName() { return APP; }
    };
    private static final ScheduledExecutorService WORKERS = Executors.newScheduledThreadPool(1, r -> {
        Thread t = new Thread(r, "BenchSysMon");
        t.setDaemon(true);
        return t;
    });
    private static ContentInformationObject entry;
    private static Path home;

    private SysMonAgent() {}

    public static void agentmain(String options) {
        try {
            agentmain0(options);
        } catch (Throwable error) {
            try {
                java.io.StringWriter sw = new java.io.StringWriter();
                error.printStackTrace(new java.io.PrintWriter(sw));
                Files.write(Paths.get("/tmp/bench-sysmon-error.txt"),
                        sw.toString().getBytes(StandardCharsets.UTF_8));
            } catch (Throwable ignored) {
            }
            throw error;
        }
    }

    private static void agentmain0(String options) {
        String[] parts = options.split("\n", -1);
        if (parts.length != 3) throw new IllegalArgumentException("Missing agent request");
        String op = parts[0];
        final Path reply = Paths.get(parts[1]);
        final Path jar = Paths.get(parts[2]);
        home = jar.getParent();
        log("agentmain op=" + op + " home=" + home + " build=1.0.6");
        WORKERS.execute(() -> {
            String result;
            try {
                result = run(op);
            } catch (Throwable error) {
                Throwable cause = error.getCause() == null ? error : error.getCause();
                result = "ERROR " + cause.getClass().getSimpleName() + " "
                        + String.valueOf(cause.getMessage()).replace('\n', ' ');
            }
            try {
                Files.write(reply.resolveSibling("reply.pending"),
                        (result + "\n").getBytes(StandardCharsets.UTF_8));
                Files.move(reply.resolveSibling("reply.pending"), reply,
                        java.nio.file.StandardCopyOption.ATOMIC_MOVE,
                        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) {
            }
        });
    }

    private static String run(String op) throws Exception {
        if ("ping".equals(op)) return "ATTACH_OK java=" + System.getProperty("java.version");
        java.util.concurrent.FutureTask<String> task = new java.util.concurrent.FutureTask<>(() -> apply(op));
        Invoker invoker = (Invoker) service(FrameworkEventDispatcher.class);
        invoker.invoke(task);
        return task.get(60, TimeUnit.SECONDS);
    }

    private static String apply(String op) {
        switch (op) {
            case "install": return install();
            case "status": return status();
            case "cleanup": return cleanup();
            case "show": Overlay.show(); return "SHOW visible=" + Overlay.isShowing();
            case "hide": Overlay.hide(); return "HIDE visible=" + Overlay.isShowing();
            case "toggle": Overlay.toggle(); return "TOGGLE visible=" + Overlay.isShowing();
            case "tree": return "TREE\n" + tree();
            case "dump": return dump();
            default: throw new IllegalArgumentException("Unknown operation " + op);
        }
    }

    private static String install() {
        CioDictionary dictionary = service(CioDictionary.class);
        String filter = gridFilter();
        CioIntent[] grid = dictionary.getCioIntentsByFilter(filter);
        if (grid == null || grid.length == 0) throw new IllegalStateException("Original app grid is not ready");
        Path icon = home.resolve("sysmon.png");
        if (!Files.isRegularFile(icon)) throw new IllegalStateException("System monitor icon is missing");
        String iconUri = icon.toUri().toASCIIString();

        CioIntent previous = find(dictionary.getCioIntents(ACTION));
        if (previous != null && previous instanceof ContentInformationObject) {
            entry = (ContentInformationObject) previous;
            try {
                entry.setCustomTextOfVisualization(TITLE);
                entry.setCustomDynamicImage(new org.dsi.ifc.global.ResourceLocator(iconUri));
                entry.setAvailable(true);
                entry.setVisible(true);
            } catch (Throwable error) {
                log("REUSE_ERROR " + error);
            }
            Overlay.start(home);
            return "MENU_REGISTERED id=" + entry.getCioIntentId() + " filter=" + filter
                    + " icon=true reused=true visible=" + Overlay.isShowing();
        }

        entry = service(AppFrameworkCioFactory.class).createCio(DEFINITION)
                .setCioName(CIO_NAME).setCioIntentName(INTENT)
                .register(ACTION, USAGE, new CioExecutor() {
                    public boolean onCioIntentRegistration(ContentInformationObject cio) { return false; }
                    public void execute(ContentInformationObject cio, CioActionParameters parameters) {
                        log("MENU_ACTION id=" + cio.getCioIntentId());
                        Overlay.toggle();
                    }
                });
        entry.setCustomTextOfVisualization(TITLE);
        entry.setCustomDynamicImage(new org.dsi.ifc.global.ResourceLocator(iconUri));
        entry.setAvailable(true);
        entry.setVisible(true);
        Overlay.start(home);
        return verify(filter, iconUri);
    }

    private static String verify(String filter, String iconUri) {
        CioIntent intent = find(service(CioDictionary.class).getCioIntentsByFilter(filter));
        if (intent == null || entry == null || intent.getCioIntentId() != entry.getCioIntentId()
                || !intent.isVisible() || !intent.isAvailable())
            throw new IllegalStateException("System monitor entry missing from active grid");
        return "MENU_REGISTERED id=" + entry.getCioIntentId() + " filter=" + filter
                + " icon=" + (iconUri != null) + " visible=" + Overlay.isShowing();
    }

    private static String status() {
        boolean inGrid = false;
        try {
            inGrid = find(service(CioDictionary.class).getCioIntentsByFilter(gridFilter())) != null;
        } catch (Throwable ignored) {
        }
        return "STATUS owned=" + (entry != null && entry.isRegistered()) + " grid=" + inGrid
                + " overlay=" + Overlay.isShowing();
    }

    private static String cleanup() {
        Overlay.stop();
        if (entry != null && entry.isRegistered()) entry.unregister();
        if (find(service(CioDictionary.class).getCioIntents(ACTION)) != null)
            throw new IllegalStateException("System monitor entry still registered");
        entry = null;
        home = null;
        return "CLEAN menu=absent overlay=removed";
    }

    private static String tree() {
        Container screen = screen();
        StringBuilder out = new StringBuilder();
        append(out, (WidgetModel) screen, 0);
        return out.toString();
    }

    private static void append(StringBuilder out, WidgetModel widget, int depth) {
        for (int i = 0; i < depth; i++) out.append("  ");
        out.append(widget.getClass().getSimpleName())
                .append(" name=").append(widget.get_name())
                .append(" abs=").append(widget.getAbsX()).append(',').append(widget.getAbsY())
                .append(" size=").append(widget.get_width()).append('x').append(widget.get_height())
                .append(" visible=").append(widget.is_visible())
                .append(" activated=").append(widget.getView() != null && widget.getView().is_activated())
                .append('\n');
        if (depth < 3 && widget instanceof Container) {
            WidgetModel[] children = ((Container) widget).getChildren();
            if (children != null) for (WidgetModel child : children) append(out, child, depth + 1);
        }
    }

    private static String dump() {
        StringBuilder out = new StringBuilder();
        try {
            Path file = Stats.FILE;
            out.append("file=").append(file).append(" exists=").append(Files.isRegularFile(file)).append('\n');
            if (Files.isRegularFile(file)) {
                String raw = new String(Files.readAllBytes(file), StandardCharsets.UTF_8);
                out.append(raw).append('\n');
                Stats stats = Stats.parse(raw);
                out.append("PARSED cpu=").append(Math.round(stats.cpu)).append('%')
                        .append(" mem=").append(stats.usedPercent()).append('%')
                        .append(" cores=").append(stats.cores)
                        .append(" freq=").append(stats.freqMhz)
                        .append(" temp=").append(stats.tempC)
                        .append(" procs=").append(stats.procs)
                        .append(" disks=").append(stats.disks.size());
            }
        } catch (Exception error) {
            out.append("ERROR ").append(error);
        }
        return out.toString();
    }

    static Container screen() {
        DesktopManager desktop = service(DesktopManager.class);
        if (!(desktop instanceof DesktopManagerImpl) || ((DesktopManagerImpl) desktop).getScreen() == null)
            throw new IllegalStateException("Original HMI desktop is not ready");
        return (Container) ((DesktopManagerImpl) desktop).getScreen();
    }

    private static String gridFilter() {
        ConfigurationManager configuration = service(ConfigurationManager.class);
        String name = configuration.isFeatureFlagSet(667) ? "DefaultSkodaSimpleGridMenuOrder" : "DefaultSimpleGridMenuOrder";
        if (configuration.getAppDefinitionDataProvider() != null) {
            for (CioFilterData data : configuration.getAppDefinitionDataProvider().getCioFilters()) {
                if (name.equals(data.getCioFilterName()) && data.getMode() == 1
                        && ACTION.equals(data.getCioIntentClassNameRef()) && USAGE.equals(data.getUsage())) {
                    return name;
                }
            }
        }
        throw new IllegalStateException("Active grid does not support dynamic MenuAction entries");
    }

    private static CioIntent find(CioIntent[] intents) {
        if (intents != null) {
            for (CioIntent intent : intents) if (INTENT.equals(intent.getCioIntentName())) return intent;
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    static <T> T service(Class<T> type) {
        BundleContext context = ServiceManager.bundleContext;
        ServiceReference reference = context == null ? null : context.getServiceReference(type.getName());
        if (reference != null) {
            try {
                Object service = context.getService(reference);
                if (type.isInstance(service)) return (T) service;
            } finally {
                context.ungetService(reference);
            }
        }
        throw new IllegalStateException("Missing HMI service " + type.getSimpleName());
    }

    private static final java.text.SimpleDateFormat TIME =
            new java.text.SimpleDateFormat("HH:mm:ss.SSS", java.util.Locale.ROOT);

    static void log(String message) {
        String stamp;
        synchronized (TIME) {
            stamp = TIME.format(new java.util.Date());
        }
        String line = "[BENCH_SYSMON] " + stamp + " " + message;
        System.out.println(line);
        try {
            Files.write(Paths.get("/tmp/bench-sysmon.log"),
                    (line + "\n").getBytes(StandardCharsets.UTF_8),
                    java.nio.file.StandardOpenOption.CREATE, java.nio.file.StandardOpenOption.APPEND);
        } catch (Exception ignored) {
        }
    }

    static void later(Runnable runnable) {
        WORKERS.schedule(() -> {
            try {
                ((Invoker) service(FrameworkEventDispatcher.class)).invoke(runnable);
            } catch (Throwable error) {
                System.err.println("BENCH_SYSMON DISPATCH_ERROR " + error);
            }
        }, 0, TimeUnit.MILLISECONDS);
    }

    static void laterAfter(Runnable runnable, long delayMillis) {
        WORKERS.schedule(() -> {
            try {
                ((Invoker) service(FrameworkEventDispatcher.class)).invoke(runnable);
            } catch (Throwable error) {
                System.err.println("BENCH_SYSMON DISPATCH_ERROR " + error);
            }
        }, delayMillis, TimeUnit.MILLISECONDS);
    }
}
