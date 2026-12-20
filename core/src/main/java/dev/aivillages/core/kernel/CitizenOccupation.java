package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.Contracts.ActorValue;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit;
import dev.aivillages.core.kernel.runtime.evidence.NativePickup;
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
     * Native pickup and joined deposit proofs both require the worker in its saved chunk.
     * Only the last stage of the interrupted attempt can hold it there. This grants no
     * execution authority and cannot renew the original allowance.
     */
    public static Map<UUID, Long> pendingSettlements(List<Jobs.Job> jobs, List<NativePickup.Entry> pickups,
                                                     List<NativeDeposit.Entry> deposits) {
        if (pickups.isEmpty() && deposits.isEmpty()) return Map.of();
        var interrupted = new HashMap<UUID, Jobs.Job>();
        for (var job : jobs)
            if (job.state() == Jobs.State.INTERRUPTED && job.current() != null && job.current().uncertain())
                interrupted.put(job.id(), job);
        if (interrupted.isEmpty()) return Map.of();
        var deadlines = new HashMap<UUID, Long>();
        var joined = new HashSet<NativeDeposit.Key>();
        for (var entry : deposits) {
            var intent = entry.intent();
            if (intent.pickupPrefix() == null) continue;
            var pickup = intent.pickupPrefix().pickup().intent();
            joined.add(pickup.key());
            if (entry.verification() == null)
                hold(interrupted, deadlines, pickup, intent.conditions().deadlineEpochMillis());
        }
        for (var entry : pickups)
            if (entry.verification() == null && !joined.contains(entry.intent().key()))
                hold(interrupted, deadlines, entry.intent(), entry.intent().conditions().deadlineEpochMillis());
        return Map.copyOf(deadlines);
    }

    private static void hold(Map<UUID, Jobs.Job> interrupted, Map<UUID, Long> deadlines,
                             NativePickup.Intent pickup, long deadline) {
        var key = pickup.key();
        var harvest = pickup.harvest().intent();
        var job = interrupted.get(key.step());
        if (job == null || !job.origin().equals(harvest.origin()) || job.generation() != key.generation()) return;
        var attempt = job.current();
        if (attempt.generation() != key.generation() || !attempt.id().equals(key.attempt())
                || !attempt.worker().equals(harvest.actor())
                || attempt.executions().stream().noneMatch(e -> e.runId().equals(harvest.run()))) return;
        deadlines.merge(attempt.worker().entityId(), Math.min(attempt.allowance().deadlineEpochMillis(), deadline), Math::max);
    }
}
