package dev.aivillages.fabric;

import org.junit.jupiter.api.Test;

import java.util.UUID;
import java.util.concurrent.CompletableFuture;

import static org.junit.jupiter.api.Assertions.*;

class SettlementReadbacksTest {
    private final SettlementReadbacks<String> reads = new SettlementReadbacks<>();
    private final UUID job = UUID.randomUUID();

    @Test void onlyTheFinalParticipantWakesItsJobAndOnlyOnce() throws InterruptedException {
        var carrier = new CompletableFuture<Void>();
        var recipient = new CompletableFuture<Void>();
        reads.watch(job, "attempt", carrier, recipient);
        recipient.complete(null);
        assertNull(reads.poll());
        var worker = Thread.startVirtualThread(() -> carrier.complete(null));
        worker.join();
        assertEquals("attempt", reads.poll());
        assertNull(reads.poll());
        assertEquals("attempt", reads.get(job)); // A wake must leave the evidence available for rechecking.
        reads.remove(job);
        assertNull(reads.get(job));
    }

    @Test void oldReadsCannotWakeOrClearAReplacementEvenWhenValuesMatch() {
        var old = new CompletableFuture<Void>();
        var older = new CompletableFuture<Void>();
        var current = new CompletableFuture<Void>();
        reads.watch(job, "same", older);
        reads.watch(job, "same", old);
        reads.watch(job, "same", current);
        old.complete(null);
        older.cancel(false);
        assertNull(reads.poll());
        current.complete(null);
        assertEquals("same", reads.poll());
        assertNull(reads.poll());
    }

    @Test void aFailedReadCanBeRetriedByRecoveryWithoutAnImmediateRetryLoop() {
        var failed = new CompletableFuture<Void>();
        reads.watch(job, "failed", failed);
        failed.completeExceptionally(new IllegalStateException());
        assertNull(reads.get(job));
        assertNull(reads.poll());
        reads.watch(job, "restored", CompletableFuture.completedFuture(null));
        assertEquals("restored", reads.poll());
        reads.remove(job);
        reads.watch(job, "cancelled", CompletableFuture.completedFuture(null));
        reads.remove(job);
        assertNull(reads.poll());
    }

    @Test void readySignalsAreBoundedAndOrderedByCompletion() {
        var slow = new CompletableFuture<Void>();
        var second = new CompletableFuture<Void>();
        reads.watch(job, "evicted", slow);
        reads.watch(UUID.randomUUID(), "second", second);
        for (int i = 0; i < 3; i++)
            reads.watch(UUID.randomUUID(), "read" + i, CompletableFuture.completedFuture(null));
        slow.complete(null);
        second.complete(null);
        assertNull(reads.get(job));
        for (int i = 0; i < 3; i++) assertEquals("read" + i, reads.poll());
        assertEquals("second", reads.poll());
        assertNull(reads.poll());
    }

    @Test void aLostNotificationDoesNotSurviveProcessRestart() {
        reads.watch(job, "pre-crash", CompletableFuture.completedFuture(null));
        var after = new SettlementReadbacks<String>();
        assertNull(after.get(job));
        assertNull(after.poll());
        after.watch(job, "replayed", CompletableFuture.completedFuture(null));
        assertEquals("replayed", after.poll());
    }
}
