package dev.aivillages.fabric.storage;

import static org.junit.jupiter.api.Assertions.*;

import dev.aivillages.core.kernel.WorldRetentionManager.Capacity;
import java.util.ArrayDeque;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

class StorageAdmissionTest {
    private static final long PAUSE = TimeUnit.MILLISECONDS.toNanos(50);

    /** Each pause advances a fake clock by 50 ms; the first scan is at 0. */
    private static boolean admit(List<Capacity> results) {
        var queue = new ArrayDeque<>(results);
        long[] now = {0};
        return StorageRegistration.admitted(queue::poll, () -> now[0], () -> now[0] += PAUSE);
    }

    /** Every scan before {@code nanos} is unavailable; the next one reads {@code then}. */
    private static List<Capacity> unavailableFor(long nanos, Capacity then) {
        var results = new java.util.ArrayList<>(Collections.nCopies((int) (nanos / PAUSE), Capacity.STORAGE_UNAVAILABLE));
        results.add(then);
        return results;
    }

    @Test void aScanInvalidatedByAConcurrentOwnerIsRetried() {
        // J06 attempt 6: a scan racing world opening read STORAGE_UNAVAILABLE and left storage read-only.
        assertTrue(admit(List.of(Capacity.STORAGE_UNAVAILABLE, Capacity.AVAILABLE)));
    }

    @Test void aSlowWorldOpeningIsWaitedForWithinTheWindow() {
        assertTrue(admit(unavailableFor(StorageRegistration.ADMISSION_WINDOW_NANOS - PAUSE, Capacity.AVAILABLE)));
    }

    @Test void aReachedLimitIsFinal() {
        assertFalse(admit(List.of(Capacity.STORAGE_LIMIT_REACHED, Capacity.AVAILABLE)));
    }

    @Test void retentionThatStaysUnavailableForTheWindowIsRefused() {
        assertFalse(admit(unavailableFor(StorageRegistration.ADMISSION_WINDOW_NANOS + PAUSE, Capacity.AVAILABLE)));
    }
}
