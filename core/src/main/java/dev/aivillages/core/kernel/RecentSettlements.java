package dev.aivillages.core.kernel;

import java.util.*;

/**
 * A job that settles stays in the hot snapshot for a short window, so a reader of hot state sees its
 * settlement before the job archive may move it to history. Jobs loaded already settled are not recent.
 */
public final class RecentSettlements {
    public static final int TICKS = 100;
    public static final int JOBS = 8;

    private final LinkedHashMap<UUID, Long> settled = new LinkedHashMap<>();
    private Set<UUID> live = Set.of();

    /** Records jobs that were live at the previous observation and are settled now. */
    public void observe(long tick, Collection<Jobs.Job> hot) {
        var nowLive = new HashSet<UUID>();var present = new HashSet<UUID>();
        for (var job : hot) {
            present.add(job.id());
            if (!job.state().terminal()) nowLive.add(job.id());
            else if (live.contains(job.id())) settled.put(job.id(), tick);
        }
        live = nowLive;
        settled.keySet().retainAll(present);
        var oldest = settled.keySet().iterator();
        while (settled.size() > JOBS) {oldest.next();oldest.remove();}
    }

    public Set<UUID> pins(long tick, boolean capturing) {
        return pins(tick);
    }

    /** Jobs settled within the last {@link #TICKS} ticks, at most {@link #JOBS}. */
    public Set<UUID> pins(long tick) {
        var pins = new HashSet<UUID>();
        settled.forEach((id, at) -> {if (tick - at < TICKS) pins.add(id);});
        return Set.copyOf(pins);
    }
}
