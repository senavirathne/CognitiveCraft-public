package dev.aivillages.fabric;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class FarmPortPathTest {
    // J06 attempts 3 and 4: a jumping villager got no path and gave up its crop or crafting table.
    @Test void airborneVillagerWaitsToLand() {
        assertTrue(FarmPort.pathDeferred(false, false, false));
    }
    @Test void groundedSwimmingOrRidingVillagerDoesNotWait() {
        assertFalse(FarmPort.pathDeferred(true, false, false));
        assertFalse(FarmPort.pathDeferred(false, true, false));
        assertFalse(FarmPort.pathDeferred(false, false, true));
    }
}
