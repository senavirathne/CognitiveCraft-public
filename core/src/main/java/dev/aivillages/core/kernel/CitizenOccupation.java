package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.Contracts.ActorValue;
import java.util.*;

/** A citizen with a live job stays still between that job's runs; finished or interrupted jobs release it. */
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
}
