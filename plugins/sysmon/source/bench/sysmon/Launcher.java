/*
 * Java Attach helper: hands the system-monitor agent JAR to a running HMI JVM.
 *
 * Usage: java -cp tools.jar:launcher.jar bench.sysmon.Launcher PID OP AGENT_JAR REPLY_FILE
 */
package bench.sysmon;

import java.lang.reflect.Method;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

public final class Launcher {
    private Launcher() {}

    public static void main(String[] args) throws Exception {
        if (args.length != 4) {
            throw new IllegalArgumentException("Usage: Launcher PID OP AGENT_JAR REPLY_FILE");
        }
        String pid = args[0];
        String op = args[1];
        Path agent = Paths.get(args[2]).toRealPath();
        Path reply = Paths.get(args[3]).toAbsolutePath().normalize();
        if (!pid.matches("[1-9][0-9]*")) {
            throw new IllegalArgumentException("PID must be numeric");
        }
        Files.deleteIfExists(reply);

        Class<?> vmClass = Class.forName("com.sun.tools.attach.VirtualMachine");
        Method attach = vmClass.getMethod("attach", String.class);
        Method loadAgent = vmClass.getMethod("loadAgent", String.class, String.class);
        Method detach = vmClass.getMethod("detach");
        Object vm = attach.invoke(null, pid);
        try {
            loadAgent.invoke(vm, agent.toString(), op + "\n" + reply + "\n" + agent);
        } finally {
            detach.invoke(vm);
        }
    }
}
