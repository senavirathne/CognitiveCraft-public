package dev.aivillages.fabric;

import java.util.concurrent.TimeUnit;

/**
 * Decides when a long server tick is reported: once for each period it stays unfinished, and once
 * more with its duration when it ends. The server thread calls started and ended; one watchdog
 * thread calls due.
 */
final class TickStallWatch {
    static final long PERIOD_NANOS = TimeUnit.SECONDS.toNanos(5);

    private record Tick(long number, long start) {}

    private volatile Tick current;
    private long number;
    private long reportedTick = -1, reportedPeriods;

    void started(long now) {
        current = new Tick(++number, now);
    }

    /** The finished tick's duration if it ran at least one period, else -1. */
    long ended(long now) {
        var tick = current;
        current = null;
        long duration = tick == null ? -1 : now - tick.start();
        return duration >= PERIOD_NANOS ? duration : -1;
    }

    /** The running tick's elapsed time when it has run into a period not yet reported, else -1. */
    long due(long now) {
        var tick = current;
        if (tick == null) return -1;
        if (tick.number() != reportedTick) {reportedTick = tick.number();reportedPeriods = 0;}
        long elapsed = now - tick.start(), periods = elapsed / PERIOD_NANOS;
        if (periods <= reportedPeriods) return -1;
        reportedPeriods = periods;
        return elapsed;
    }
}
