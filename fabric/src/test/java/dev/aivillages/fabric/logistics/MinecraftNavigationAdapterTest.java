package dev.aivillages.fabric.logistics;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

final class MinecraftNavigationAdapterTest {
    @Test void impossibleSearchStopsBeforeProbingChunksButIncludesTheArrivalBoundary() {
        assertTrue(MinecraftNavigationAdapter.beyondReach(Math.hypot(99_997, 100_000), 64, 1.5));
        assertTrue(MinecraftNavigationAdapter.beyondReach(6.01, 5, 1));
        assertFalse(MinecraftNavigationAdapter.beyondReach(6, 5, 1));
        assertFalse(MinecraftNavigationAdapter.beyondReach(5.5, 5, 1));
    }
    @Test void airborneActorDefersItsPathSearch() {
        assertTrue(MinecraftNavigationAdapter.pathDeferred(false, false, false));
    }
    @Test void groundedSwimmingOrRidingActorDoesNotDefer() {
        assertFalse(MinecraftNavigationAdapter.pathDeferred(true, false, false));
        assertFalse(MinecraftNavigationAdapter.pathDeferred(false, true, false));
        assertFalse(MinecraftNavigationAdapter.pathDeferred(false, false, true));
    }
}
