package dev.aivillages.fabric;

import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.Locale;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class NativeCutPointsTest {
    @Test
    void everyPointHasTheFrozenCutWireName() {
        for (var point : NativeCutPoints.Point.values())
            assertEquals(point.name().toLowerCase(Locale.ROOT).replace('_', '-'), point.wire());
        assertEquals(NativeCutPoints.Point.values().length,
                Arrays.stream(NativeCutPoints.Point.values()).map(NativeCutPoints.Point::wire).distinct().count());
    }

    @Test
    void reachingAPointWithoutAnObserverDoesNothing() {
        assertDoesNotThrow(() -> NativeCutPoints.reach(NativeCutPoints.Point.SETTLEMENT_ACKNOWLEDGED, UUID.randomUUID(), null, 1));
    }

    @Test
    void aCutNamesItsPointAndSubject() {
        assertThrows(NullPointerException.class, () -> new NativeCutPoints.Cut(null, UUID.randomUUID(), null, 0));
        assertThrows(NullPointerException.class,
                () -> new NativeCutPoints.Cut(NativeCutPoints.Point.REGISTRATION_BEFORE_MARKER, null, null, 0));
    }
}
