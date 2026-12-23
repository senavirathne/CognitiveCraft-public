package dev.aivillages.fabric;

import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import net.minecraft.world.entity.npc.villager.Villager;
import dev.aivillages.fabric.mixin.PathNavigationAccessor;

/** Server-thread custody. The existing run/attempt UUID identifies this generation of work. */
final class GatewayControl {
    private static final Bindings RUNS = new Bindings();
    private GatewayControl() { }

    // Entity UUIDs survive unloading. A new native instance cannot use the old instance's path.
    static final class Bindings {
        private record Binding(int incarnation, UUID run) { }
        private final Map<UUID, Binding> held = new HashMap<>();

        boolean acquire(UUID entity, int incarnation, UUID run) {
            var binding = new Binding(incarnation, Objects.requireNonNull(run));
            var previous = held.putIfAbsent(entity, binding);
            return previous == null || previous.equals(binding);
        }

        UUID owner(UUID entity, int incarnation) {
            var binding = held.get(entity);
            return binding != null && binding.incarnation() == incarnation ? binding.run() : null;
        }

        boolean release(UUID entity, UUID run) {
            var binding = held.get(entity);
            return binding != null && binding.run().equals(run) && held.remove(entity, binding);
        }
    }

    static boolean acquire(Villager villager, UUID runId) {
        if (AiVillages.session() != null && AiVillages.session().controls(villager)) return false;
        var kernel = AiVillages.kernel();
        if (kernel != null && kernel.logisticsCustodyHeld(villager.getUUID(), runId)) return false;
        return RUNS.acquire(villager.getUUID(), villager.getId(), runId);
    }
    static boolean holds(Villager villager, UUID runId) {
        return runId != null && runId.equals(owner(villager));
    }
    static boolean controls(Villager villager) {
        if (owner(villager) != null) return true;
        var kernel = AiVillages.kernel();
        return kernel != null && kernel.logisticsCustodyHeld(villager.getUUID(), null);
    }
    static UUID owner(Villager villager) {
        return RUNS.owner(villager.getUUID(), villager.getId());
    }
    static void stopInputs(Villager v, UUID runId) {
        if (holds(v, runId)) clearPathInputs(v);
    }

    /** Retire steering on a custody transition. Do not alter position, gravity or momentum. */
    static void clearPathInputs(Villager v) {
        v.getNavigation().stop();
        // Vanilla stop() alone leaves a queued recompute and the previous movement impulse.
        ((PathNavigationAccessor)v.getNavigation()).cognitivecraft$setHasDelayedRecomputation(false);
        v.getMoveControl().setWantedPosition(v.getX(), v.getY(), v.getZ(), 0.0);
        v.setXxa(0.0F);
        v.setYya(0.0F);
        v.setSpeed(0.0F);
    }
    static boolean releaseByEntity(UUID entityId, UUID runId) {
        return RUNS.release(entityId, runId);
    }
    static void clearForServerLifecycle() { RUNS.held.clear(); }
}
