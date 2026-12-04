package dev.aivillages.fabric.logistics;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

final class MinecraftNavigationAdapterTest {
    @Test void airborneActorDefersItsPathSearch() {
        assertTrue(MinecraftNavigationAdapter.pathDeferred(false, false, false));
    }
    @Test void groundedSwimmingOrRidingActorDoesNotDefer() {
        assertFalse(MinecraftNavigationAdapter.pathDeferred(true, false, false));
        assertFalse(MinecraftNavigationAdapter.pathDeferred(false, true, false));
        assertFalse(MinecraftNavigationAdapter.pathDeferred(false, false, true));
    }
}
