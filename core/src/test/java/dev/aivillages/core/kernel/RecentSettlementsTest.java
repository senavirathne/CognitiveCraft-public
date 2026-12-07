package dev.aivillages.core.kernel;

import static org.junit.jupiter.api.Assertions.*;

import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.Jobs.Job;
import dev.aivillages.core.kernel.Jobs.State;
import java.util.*;
import org.junit.jupiter.api.Test;

class RecentSettlementsTest {
    private static final TrustedContext OWNER =
            new TrustedContext(new PrincipalRef(UUID.randomUUID()), new ScopeRef(UUID.randomUUID(), UUID.randomUUID()));
    private static final ValidatedRequest REQUEST = new ValidatedRequest(
            new CapabilityRequest(new CapabilityId("cognitivecraft:follow", 1), Map.of()),
            OWNER, new ObservationRef(UUID.randomUUID(), 1, "minecraft:overworld"));

    private static Job job(UUID id, State state) {
        Outcomes.Reason reason = switch (state) {
            case CANCELLED -> Outcomes.Reason.CANCELLED;
            case FAILED -> Outcomes.Reason.TARGET_UNAVAILABLE;
            default -> null;
        };
        return new Job(id, UUID.randomUUID(), 1, REQUEST, null, List.of(), List.of(), state, reason, null,
                new Budgets.Limits(Map.of(Budgets.Kind.CALLS, 1L), Long.MAX_VALUE), Map.of(), 0, List.of(), List.of());
    }

    @Test void aJobThatSettlesStaysPinnedForTheWindow() {
        var recent = new RecentSettlements();
        UUID id = UUID.randomUUID();
        recent.observe(10, List.of(job(id, State.ACTIVE)));
        recent.observe(20, List.of(job(id, State.SUCCEEDED)));
        assertEquals(Set.of(id), recent.pins(20));
        assertEquals(Set.of(id), recent.pins(20 + RecentSettlements.TICKS - 1));
        assertEquals(Set.of(), recent.pins(20 + RecentSettlements.TICKS));
    }

    @Test void aJobFirstSeenSettledIsNotRecent() {
        var recent = new RecentSettlements();
        recent.observe(10, List.of(job(UUID.randomUUID(), State.FAILED)));
        assertEquals(Set.of(), recent.pins(10));
    }

    @Test void onlyTheMostRecentSettlementsArePinned() {
        var recent = new RecentSettlements();
        var live = new ArrayList<Job>();var settled = new ArrayList<Job>();
        for (int i = 0; i < RecentSettlements.JOBS + 2; i++) {
            UUID id = UUID.randomUUID();live.add(job(id, State.ACTIVE));settled.add(job(id, State.SUCCEEDED));
        }
        recent.observe(1, live);
        for (int i = 0; i < settled.size(); i++) {
            var now = new ArrayList<>(live);
            for (int s = 0; s <= i; s++) now.set(s, settled.get(s));
            recent.observe(2 + i, now);
        }
        var expected = new HashSet<UUID>();
        for (int i = 2; i < settled.size(); i++) expected.add(settled.get(i).id());
        assertEquals(expected, recent.pins(2 + settled.size()));
    }

    @Test void aJobThatLeavesTheHotSnapshotIsForgotten() {
        var recent = new RecentSettlements();
        UUID id = UUID.randomUUID();
        recent.observe(1, List.of(job(id, State.ACTIVE)));
        recent.observe(2, List.of(job(id, State.CANCELLED)));
        recent.observe(3, List.of());
        assertEquals(Set.of(), recent.pins(3));
    }
}
