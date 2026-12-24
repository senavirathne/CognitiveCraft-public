package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.fabric.runtime.evidence.DepositParticipantState;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

final class CraftWakeupsTest {
    private final CraftWakeups cache = new CraftWakeups();
    private final UUID job = UUID.randomUUID();
    private final Jobs.Guard before = new Jobs.Guard(3, 0), waiting = new Jobs.Guard(4, 0);

    @Test void workerBecomesEligibleOnOwnerPublicationWithoutRepeatedDiscovery() {
        var checks = new AtomicInteger();
        for (long tick = 100; tick < 170; tick++)
            assertFalse(cache.eligible(job, before, false, tick, 4, () -> checks.incrementAndGet() > 1));
        assertEquals(1, checks.get());
        assertTrue(cache.eligible(job, before, false, 170, 5, () -> checks.incrementAndGet() > 1));
        assertEquals(2, checks.get());
    }

    @Test void restockCombinesEventsWithoutActivatingOrEditingNativeEvidence() {
        var first = new DepositParticipantState();
        var second = new DepositParticipantState();
        var unrelated = new DepositParticipantState();
        cache.stale(job, before, 10, List.of(first.onNextMutation(),second.onNextMutation()));
        unrelated.mutation();
        assertFalse(cache.eligible(job, waiting, true, 11, 6, () -> fail("still waiting")));
        second.mutation();
        second.mutation();
        assertTrue(cache.eligible(job, waiting, true, 12, 6, () -> true));
        assertFalse(first.active());
        assertFalse(second.active());
        assertEquals(0, second.revision());
        cache.stale(job, waiting, 13, List.of(second.onNextMutation()));
        assertFalse(cache.eligible(job, new Jobs.Guard(5,0), true, 14, 7, () -> true));
        assertTrue(cache.eligible(job, new Jobs.Guard(5,0), true, 113, 7, () -> true));
    }

    @Test void staleOrLostSubscriptionsCannotBlockNewGenerationOrGrantAWorker() {
        var first = new DepositParticipantState();
        cache.stale(job, before, 10, List.of(first.onNextMutation()));
        assertTrue(new CraftWakeups().eligible(job, waiting, true, 11, 5, () -> true));
        assertTrue(cache.eligible(job, new Jobs.Guard(4,1), true, 11, 5, () -> true));
        cache.stale(job, before, 12, List.of(first.onNextMutation()));
        first.mutation();
        assertFalse(cache.eligible(job, waiting, true, 13, 6, () -> false));
        assertTrue(cache.eligible(job, waiting, true, 14, 7, () -> true));
    }

    @Test void fullCacheRechecksEvictedInterestAndNoticeDoesNotReplaceTheGuard() {
        cache.stale(job, before, 0, List.of());
        for (int i = 0; i < 32; i++) cache.stale(UUID.randomUUID(), before, 0, List.of());
        assertTrue(cache.eligible(job, waiting, true, 1, 1, () -> true));
        cache.stale(job, before, 2, List.of());
        assertTrue(cache.eligible(job, new Jobs.Guard(6,0), true, 3, 2, () -> true));
    }

    @Test void blockedSourceRetainsItsOwnGuardUntilChangeOrRecovery() {
        var source = new dev.aivillages.fabric.runtime.evidence.HarvestSourceState();
        cache.awaitMutation(job, waiting, 2, List.of(source.onNextMutation()));
        assertFalse(cache.eligible(job, waiting, true, 3, 7, () -> true));
        source.mutation(net.minecraft.core.BlockPos.ZERO);
        assertTrue(cache.eligible(job, waiting, true, 4, 7, () -> true));
        cache.awaitMutation(job, waiting, 4, List.of(source.onNextMutation()));
        assertFalse(cache.eligible(job, waiting, true, 103, 7, () -> true));
        assertTrue(cache.eligible(job, waiting, true, 104, 7, () -> true));
    }
}
