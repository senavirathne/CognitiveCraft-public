package dev.aivillages.core.kernel;

import static org.junit.jupiter.api.Assertions.*;

import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.Jobs.Job;
import dev.aivillages.core.kernel.Jobs.State;
import java.util.*;
import org.junit.jupiter.api.Test;

class CitizenOccupationTest {
    private static final TrustedContext OWNER =
            new TrustedContext(new PrincipalRef(UUID.randomUUID()), new ScopeRef(UUID.randomUUID(), UUID.randomUUID()));

    private static Job job(State state, Map<String, Value> arguments) {
        var request = new ValidatedRequest(new CapabilityRequest(new CapabilityId("cognitivecraft:follow", 1), arguments),
                OWNER, new ObservationRef(UUID.randomUUID(), 1, "minecraft:overworld"));
        Outcomes.Reason reason = switch (state) {
            case CANCELLED -> Outcomes.Reason.CANCELLED;
            case INTERRUPTED -> Outcomes.Reason.INTERRUPTED;
            case FAILED -> Outcomes.Reason.TARGET_UNAVAILABLE;
            default -> null;
        };
        return new Job(UUID.randomUUID(), UUID.randomUUID(), 1, request, null, List.of(), List.of(), state, reason, null,
                new Budgets.Limits(Map.of(Budgets.Kind.CALLS, 1L), Long.MAX_VALUE), Map.of(), 0, List.of(), List.of());
    }

    private static Job job(State state, UUID entity) {
        return job(state, Map.of("actor", new ActorValue(new ActorRef(UUID.randomUUID(), entity, "minecraft:overworld"))));
    }

    @Test void liveJobsHoldTheirCitizenBetweenRuns() {
        for (State state : List.of(State.READY, State.WAITING, State.ACTIVE, State.CANCELLING)) {
            UUID entity = UUID.randomUUID();
            assertEquals(Set.of(entity), CitizenOccupation.entities(List.of(job(state, entity))), state.name());
        }
    }

    @Test void finishedOrInterruptedJobsReleaseTheirCitizen() {
        for (State state : List.of(State.SUCCEEDED, State.FAILED, State.CANCELLED, State.INTERRUPTED))
            assertEquals(Set.of(), CitizenOccupation.entities(List.of(job(state, UUID.randomUUID()))), state.name());
    }

    @Test void aJobWithoutAnActorHoldsNoCitizen() {
        assertEquals(Set.of(), CitizenOccupation.entities(List.of(job(State.ACTIVE, Map.of()))));
    }
}
