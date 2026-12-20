package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.Contracts.ActorValue;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit;
import java.util.*;

/** Brain custody between live runs and during bounded native settlement. */
public final class CitizenOccupation {
    private static final Set<Jobs.State> LIVE =
            EnumSet.of(Jobs.State.READY, Jobs.State.WAITING, Jobs.State.ACTIVE, Jobs.State.CANCELLING);

    private CitizenOccupation() { }

    /** Entity ids of the citizens responsible for live jobs. */
    public static Set<UUID> entities(List<Jobs.Job> jobs) {
        var held = new HashSet<UUID>();
        for (var job : jobs)
            if (LIVE.contains(job.state()) && job.request().request().arguments().get("actor") instanceof ActorValue actor)
                held.add(actor.value().entityId());
        return Set.copyOf(held);
    }

    /**
     * A restored deposit still needs the worker in its saved chunk until verification.
     * Suppress autonomous wandering only for the matching interrupted attempt. This
     * grants no execution authority and cannot renew either original deadline.
     */
    public static Map<UUID, Long> pendingDeposits(List<Jobs.Job> jobs, List<NativeDeposit.Entry> entries) {
        if (entries.isEmpty()) return Map.of();
        var interrupted = new HashMap<UUID, Jobs.Job>();
        for (var job : jobs)
            if (job.state() == Jobs.State.INTERRUPTED && job.current() != null && job.current().uncertain())
                interrupted.put(job.id(), job);
        var deadlines = new HashMap<UUID, Long>();
        for (var entry : entries) {
            var intent = entry.intent();
            if (entry.verification() != null || intent.pickupPrefix() == null) continue;
            var key = intent.key();
            var job = interrupted.get(key.step());
            if (job == null || !job.origin().equals(intent.origin()) || job.generation() != key.generation()) continue;
            var attempt = job.current();
            if (attempt.generation() != key.generation() || !attempt.id().equals(key.attempt())
                    || !attempt.worker().equals(intent.pickupPrefix().pickup().result().receipt().actor())
                    || attempt.executions().stream().noneMatch(e -> e.runId().equals(intent.run()))) continue;
            long deadline = Math.min(attempt.allowance().deadlineEpochMillis(), intent.conditions().deadlineEpochMillis());
            deadlines.merge(attempt.worker().entityId(), deadline, Math::max);
        }
        return Map.copyOf(deadlines);
    }
}
