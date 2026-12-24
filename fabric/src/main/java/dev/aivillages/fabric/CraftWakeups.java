package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Jobs;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;
import java.util.function.BooleanSupplier;

/**
 * Disposable interests for the existing dispatch page. No callbacks into Minecraft,
 * no retained inventories, no authority to start, pay for or settle an attempt.
 * A restart loses this cache and rechecks the saved job on its first eligible slice.
 */
final class CraftWakeups {
    private static final int CAPACITY = 32;
    private static final long RECOVERY_TICKS = 100;

    private record Interest(Jobs.Guard guard, long tick, List<BooleanSupplier> notices) {
        boolean quiet(Jobs.Guard current, long now) {
            return guard.equals(current) && now >= tick && now - tick < RECOVERY_TICKS
                    && notices.stream().noneMatch(BooleanSupplier::getAsBoolean);
        }
    }
    private final LinkedHashMap<UUID, Interest> stock = new LinkedHashMap<>();
    private final LinkedHashMap<UUID, Interest> busy = new LinkedHashMap<>();
    private long publication = -1;

    /** A failed resolution either publishes the waiting transition or debits the observation.
     * Only that immediate successor may inherit these notifications. */
    void stale(UUID job, Jobs.Guard before, long tick, List<BooleanSupplier> notices) {
        if (before.revision() == Long.MAX_VALUE) return;
        var after = new Jobs.Guard(before.revision() + 1, before.generation());
        awaitMutation(job, after, tick, notices);
    }

    /** A previously charged, closed attempt is already waiting on this guard. */
    void awaitMutation(UUID job, Jobs.Guard guard, long tick, List<BooleanSupplier> notices) {
        remember(stock, job, new Interest(guard, tick, List.copyOf(notices)));
    }

    boolean eligible(UUID job, Jobs.Guard guard, boolean stale, long tick, long revision, BooleanSupplier available) {
        if (revision != publication) {
            // Worker ownership can change only on a published Jobs snapshot.
            busy.clear();
            publication = revision;
        }
        var materials = stock.get(job);
        if (stale && materials != null && materials.quiet(guard, tick)) return false;
        stock.remove(job);
        var worker = busy.get(job);
        if (worker != null && worker.quiet(guard, tick)) return false;
        if (!available.getAsBoolean()) {
            remember(busy, job, new Interest(guard, tick, List.of()));
            return false;
        }
        busy.remove(job);
        return true;
    }

    private static void remember(LinkedHashMap<UUID, Interest> cache, UUID job, Interest interest) {
        cache.putLast(job, interest);
        if (cache.size() > CAPACITY) cache.pollFirstEntry();
    }
}
