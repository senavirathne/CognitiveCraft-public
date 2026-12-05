package dev.aivillages.fabric.storage;

import static org.junit.jupiter.api.Assertions.*;

import dev.aivillages.core.kernel.WorldRetentionManager.Capacity;
import java.util.ArrayDeque;
import java.util.List;
import org.junit.jupiter.api.Test;

class StorageAdmissionTest {
    private static boolean admit(Capacity... results) {
        var queue = new ArrayDeque<>(List.of(results));
        return StorageRegistration.admitted(queue::poll, () -> { });
    }

    @Test void aScanInvalidatedByAConcurrentOwnerIsRetried() {
        // J06 attempt 6: a scan racing world opening read STORAGE_UNAVAILABLE and left storage read-only.
        assertTrue(admit(Capacity.STORAGE_UNAVAILABLE, Capacity.AVAILABLE));
    }

    @Test void aReachedLimitIsFinal() {
        assertFalse(admit(Capacity.STORAGE_LIMIT_REACHED, Capacity.AVAILABLE));
    }

    @Test void retentionThatStaysUnavailableIsRefused() {
        assertFalse(admit(Capacity.STORAGE_UNAVAILABLE, Capacity.STORAGE_UNAVAILABLE, Capacity.STORAGE_UNAVAILABLE,
                Capacity.STORAGE_UNAVAILABLE, Capacity.STORAGE_UNAVAILABLE, Capacity.AVAILABLE));
    }
}
