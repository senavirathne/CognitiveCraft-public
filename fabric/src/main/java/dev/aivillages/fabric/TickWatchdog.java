package dev.aivillages.fabric;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;

/**
 * Logs the server thread's stack while a tick runs past {@link TickStallWatch#PERIOD_NANOS}, so a
 * single stall is enough to attribute it. Time between ticks is not watched: an empty server may
 * pause ticking.
 */
final class TickWatchdog {
    private TickWatchdog() {}

    static void register() {
        var watch = new TickStallWatch();
        var poller = new ScheduledExecutorService[1];
        ServerTickEvents.START_SERVER_TICK.register(server -> watch.started(System.nanoTime()));
        ServerTickEvents.END_SERVER_TICK.register(server -> {
            long duration = watch.ended(System.nanoTime());
            if (duration >= 0) AiVillages.LOG.warn("Server tick ran {} ms", duration / 1_000_000);
        });
        ServerLifecycleEvents.SERVER_STARTED.register(server -> {
            var thread = server.getRunningThread();
            poller[0] = Executors.newSingleThreadScheduledExecutor(task -> {
                var daemon = new Thread(task, "ai-villages-tick-watchdog");
                daemon.setDaemon(true);
                return daemon;
            });
            poller[0].scheduleWithFixedDelay(() -> {
                long elapsed = watch.due(System.nanoTime());
                if (elapsed >= 0) AiVillages.LOG.warn("Server tick running for {} ms; server thread stack:{}", elapsed / 1_000_000, stack(thread));
            }, 1, 1, TimeUnit.SECONDS);
        });
        ServerLifecycleEvents.SERVER_STOPPED.register(server -> {
            if (poller[0] != null) poller[0].shutdownNow();
            poller[0] = null;
        });
    }

    private static String stack(Thread thread) {
        var text = new StringBuilder();
        for (var frame : thread.getStackTrace()) text.append("\n\tat ").append(frame);
        return text.toString();
    }
}
