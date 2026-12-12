package bench.sysmon;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;

/**
 * One sample of the host system counters, parsed from the collector file.
 *
 * The collector (hmi/collect.sh) runs outside the HMI JVM and publishes a flat
 * key=value file atomically every second; the HMI's Smack label cannot read
 * /proc/stat reliably, so the agent only ever reads this file.
 */
final class Stats {
    static final Path FILE = Paths.get("/tmp/sysmon-stats");

    final long ts;
    final int cores;
    final double cpu;
    final double[] corePct;
    final long memTotalKb;
    final long memAvailKb;
    final long memFreeKb;
    final long memBuffersKb;
    final long memCachedKb;
    final long swapTotalKb;
    final long swapFreeKb;
    final double load1;
    final double load5;
    final double load15;
    final long uptimeSec;
    final int freqMhz;
    final int freqMaxMhz;
    final String governor;
    final int tempC;
    final int procs;
    final List<Disk> disks;

    static final class Disk {
        final String mount;
        final long totalKb;
        final long usedKb;
        final long availKb;

        Disk(String mount, long totalKb, long usedKb, long availKb) {
            this.mount = mount;
            this.totalKb = totalKb;
            this.usedKb = usedKb;
            this.availKb = availKb;
        }

        int percent() {
            return totalKb > 0 ? (int) Math.round(usedKb * 100.0 / totalKb) : 0;
        }
    }

    private Stats(Builder b) {
        ts = b.ts;
        cores = b.cores;
        cpu = b.cpu;
        corePct = b.corePct;
        memTotalKb = b.memTotalKb;
        memAvailKb = b.memAvailKb;
        memFreeKb = b.memFreeKb;
        memBuffersKb = b.memBuffersKb;
        memCachedKb = b.memCachedKb;
        swapTotalKb = b.swapTotalKb;
        swapFreeKb = b.swapFreeKb;
        load1 = b.load1;
        load5 = b.load5;
        load15 = b.load15;
        uptimeSec = b.uptimeSec;
        freqMhz = b.freqMhz;
        freqMaxMhz = b.freqMaxMhz;
        governor = b.governor;
        tempC = b.tempC;
        procs = b.procs;
        disks = b.disks;
    }

    int usedPercent() {
        return memTotalKb > 0 ? (int) Math.round((memTotalKb - memAvailKb) * 100.0 / memTotalKb) : 0;
    }

    long usedKb() {
        return Math.max(0, memTotalKb - memAvailKb);
    }

    long cacheKb() {
        return Math.max(0, memBuffersKb + memCachedKb);
    }

    /** Root file system usage, or any disk when "/" is missing. */
    Disk rootDisk() {
        for (Disk disk : disks) if ("/".equals(disk.mount)) return disk;
        return disks.isEmpty() ? null : disks.get(0);
    }

    double core(int index) {
        return index >= 0 && index < corePct.length ? corePct[index] : 0;
    }

    boolean stale(long nowMillis) {
        return nowMillis - ts * 1000L > 12000L;
    }

    static Stats read() {
        try {
            if (!Files.isRegularFile(FILE)) return null;
            return parse(new String(Files.readAllBytes(FILE), StandardCharsets.UTF_8));
        } catch (Exception error) {
            return null;
        }
    }

    static Stats parse(String text) {
        Builder b = new Builder();
        int coreCount = 0;
        for (String line : text.split("\n")) {
            int eq = line.indexOf('=');
            if (eq <= 0) continue;
            String key = line.substring(0, eq).trim();
            String value = line.substring(eq + 1).trim();
            switch (key) {
                case "ts": b.ts = l(value); break;
                case "cores": b.cores = (int) l(value); break;
                case "cpu": b.cpu = d(value); break;
                case "cores_pct": {
                    String[] parts = value.split("\\|");
                    double[] pct = new double[parts.length];
                    for (int i = 0; i < parts.length; i++) pct[i] = d(parts[i]);
                    b.corePct = pct;
                    coreCount = pct.length;
                    break;
                }
                case "mem_total_kb": b.memTotalKb = l(value); break;
                case "mem_avail_kb": b.memAvailKb = l(value); break;
                case "mem_free_kb": b.memFreeKb = l(value); break;
                case "mem_buffers_kb": b.memBuffersKb = l(value); break;
                case "mem_cached_kb": b.memCachedKb = l(value); break;
                case "swap_total_kb": b.swapTotalKb = l(value); break;
                case "swap_free_kb": b.swapFreeKb = l(value); break;
                case "load": {
                    String[] parts = value.split("\\s+");
                    if (parts.length > 0) b.load1 = d(parts[0]);
                    if (parts.length > 1) b.load5 = d(parts[1]);
                    if (parts.length > 2) b.load15 = d(parts[2]);
                    break;
                }
                case "uptime": b.uptimeSec = l(value); break;
                case "freq_mhz": b.freqMhz = (int) l(value); break;
                case "freq_max_mhz": b.freqMaxMhz = (int) l(value); break;
                case "governor": b.governor = value; break;
                case "temp_c": b.tempC = (int) l(value); break;
                case "procs": b.procs = (int) l(value); break;
                case "disk": {
                    String[] parts = value.split("\\|");
                    if (parts.length == 4) {
                        b.disks.add(new Disk(parts[0], l(parts[1]), l(parts[2]), l(parts[3])));
                    }
                    break;
                }
                default: break;
            }
        }
        if (b.cores <= 0) b.cores = coreCount;
        return new Stats(b);
    }

    private static long l(String value) {
        try {
            return Long.parseLong(value.trim());
        } catch (Exception error) {
            return 0;
        }
    }

    private static double d(String value) {
        try {
            return Double.parseDouble(value.trim());
        } catch (Exception error) {
            return 0;
        }
    }

    private static final class Builder {
        long ts;
        int cores;
        double cpu;
        double[] corePct = new double[0];
        long memTotalKb;
        long memAvailKb;
        long memFreeKb;
        long memBuffersKb;
        long memCachedKb;
        long swapTotalKb;
        long swapFreeKb;
        double load1, load5, load15;
        long uptimeSec;
        int freqMhz;
        int freqMaxMhz;
        String governor = "";
        int tempC = -1;
        int procs;
        final List<Disk> disks = new ArrayList<>();
    }
}
