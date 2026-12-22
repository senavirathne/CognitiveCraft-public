package dev.aivillages.fabric;

import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;

/**
 * Transient hints for the server's settlement pass. I/O callbacks only signal a
 * completed batch. They never touch the world, advance a job or publish credit.
 */
final class SettlementReadbacks<T> {
    private static final int CAPACITY = 4;
    private record Batch<T>(T value, CompletableFuture<Void> completion) {}
    private final LinkedHashMap<UUID, Batch<T>> reads = new LinkedHashMap<>();
    private final LinkedHashSet<UUID> ready = new LinkedHashSet<>();

    void watch(UUID id, T value, CompletableFuture<?>... frames) {
        if (frames.length == 0) throw new IllegalArgumentException("Missing participant reads");
        var completion = CompletableFuture.allOf(frames);
        synchronized (this) {
            remove(id);
            if (reads.size() == CAPACITY) remove(reads.firstEntry().getKey());
            reads.put(id, new Batch<>(value, completion));
        }
        // Install first, including when every frame is already cached.
        completion.whenComplete((ignored, failure) -> signal(id, completion, failure));
    }

    private synchronized void signal(UUID id, CompletableFuture<Void> completion, Throwable failure) {
        var batch = reads.get(id);
        if (batch == null || batch.completion() != completion) return;
        if (failure == null) ready.add(id);
        else remove(id); // The recovery pass can request a fresh read.
    }

    synchronized T get(UUID id) {
        var batch = reads.get(id);
        return batch == null ? null : batch.value();
    }

    synchronized T poll() {
        return ready.isEmpty() ? null : reads.get(ready.removeFirst()).value();
    }

    synchronized void remove(UUID id) {
        reads.remove(id);
        ready.remove(id);
    }
}
