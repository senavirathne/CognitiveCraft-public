package dev.aivillages.fabric;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

class TickStallWatchTest {
    private static final long PERIOD = TickStallWatch.PERIOD_NANOS;

    @Test void aTickWithinThePeriodIsNeverReported() {
        var watch = new TickStallWatch();
        watch.started(0);
        assertEquals(-1, watch.due(PERIOD - 1));
        assertEquals(-1, watch.ended(PERIOD - 1));
    }

    @Test void aLongTickIsReportedOncePerPeriodItStaysUnfinished() {
        var watch = new TickStallWatch();
        watch.started(0);
        assertEquals(PERIOD, watch.due(PERIOD));
        assertEquals(-1, watch.due(PERIOD + 1));
        assertEquals(2 * PERIOD + 7, watch.due(2 * PERIOD + 7));
        assertEquals(3 * PERIOD, watch.ended(3 * PERIOD));
        assertEquals(-1, watch.due(4 * PERIOD));
    }

    @Test void aLatePollReportsOnceForThePeriodsItMissed() {
        var watch = new TickStallWatch();
        watch.started(0);
        assertEquals(3 * PERIOD, watch.due(3 * PERIOD));
        assertEquals(-1, watch.due(3 * PERIOD + 1));
    }

    @Test void eachTickIsJudgedFromItsOwnStart() {
        var watch = new TickStallWatch();
        watch.started(0);
        assertEquals(PERIOD, watch.due(PERIOD));
        watch.ended(PERIOD + 1);
        watch.started(PERIOD + 2);
        assertEquals(-1, watch.due(2 * PERIOD));
        assertEquals(PERIOD, watch.due(2 * PERIOD + 2));
    }
}
