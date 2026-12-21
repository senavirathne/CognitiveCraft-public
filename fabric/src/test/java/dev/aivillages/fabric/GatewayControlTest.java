package dev.aivillages.fabric;

import java.util.UUID;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class GatewayControlTest {
    @Test void reloadedEntityCannotInheritTheDepartedActorsControl() {
        var bindings = new GatewayControl.Bindings();
        UUID entity = UUID.randomUUID(), first = UUID.randomUUID(), next = UUID.randomUUID();
        assertTrue(bindings.acquire(entity, 10, first));
        assertTrue(bindings.acquire(entity, 10, first));
        assertFalse(bindings.acquire(entity, 10, next));
        assertNull(bindings.owner(entity, 11));
        assertFalse(bindings.acquire(entity, 11, first));
        assertFalse(bindings.acquire(entity, 11, next));
        assertFalse(bindings.release(entity, next));
        assertEquals(first, bindings.owner(entity, 10));
        assertTrue(bindings.release(entity, first));
        assertTrue(bindings.acquire(entity, 11, next));
        assertFalse(bindings.release(entity, first));
        assertEquals(next, bindings.owner(entity, 11));
        assertNull(bindings.owner(entity, 10));
        assertTrue(bindings.release(entity, next));
        assertNull(bindings.owner(entity, 11));
    }
}
