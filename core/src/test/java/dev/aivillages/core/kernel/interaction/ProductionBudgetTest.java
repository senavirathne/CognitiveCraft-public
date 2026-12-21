package dev.aivillages.core.kernel.interaction;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static dev.aivillages.core.kernel.Budgets.Kind.*;
import static dev.aivillages.core.kernel.production.planning.PlanningModel.*;
import static org.junit.jupiter.api.Assertions.*;

final class ProductionBudgetTest {
    private final AssistanceRuntimeAdapterTest.Fixture f = new AssistanceRuntimeAdapterTest.Fixture();
    private final ProductionActivityPlanner planner = new ProductionActivityPlanner();

    @Test void keepTheQuoteForPlanningAndChargeTravelAndTicksAgainstTheUnspentRoot() {
        var root = f.waiting();
        var frame = f.frame(root, 2, 1100);
        var decision = planner.propose(root, frame, Memory.empty(), f.limits, ignored -> true);
        assertEquals(new Cost(2, 3, 20), decision.plan().actions().getFirst().allowance());
        var bound = decision.proposal().allowance();
        assertEquals(128, bound.maximum(TRAVEL_BLOCKS));
        assertEquals(2398, bound.maximum(ELAPSED_TICKS));
        assertEquals(3, bound.maximum(ATTEMPTED_EFFECTS));
        assertEquals(0, bound.maximum(COMMITTED_EFFECTS));
        assertEquals(root.allowance().deadlineEpochMillis(), bound.deadlineEpochMillis());
        var residual = new Budgets.Limits(Map.of(TRAVEL_BLOCKS, 19L, ELAPSED_TICKS, 61L,
                ATTEMPTED_EFFECTS, 3L, COMMITTED_EFFECTS, 3L), bound.deadlineEpochMillis());
        assertEquals(residual, planner.propose(root, frame, Memory.empty(), residual, ignored -> true).proposal().allowance());
    }

    @Test void insufficientTravelOrExpiredRootStillFailsAdmission() {
        var job = f.waiting();
        var spent = new Jobs.Job(job.id(), job.id(), job.revision(), f.request, null, job.dependencies(),
                job.children(), Jobs.State.WAITING, null, null, f.limits, Map.of(TRAVEL_BLOCKS, 127L),
                job.generation(), job.attempts(), job.events(), null, f.activity, job.assistance());
        assertNull(planner.propose(spent, f.frame(spent, 2, 1100), Memory.empty(), f.limits, ignored -> true).proposal());
        assertNull(planner.propose(job, f.frame(job, 2, f.limits.deadlineEpochMillis()),
                Memory.empty(), f.limits, ignored -> true).proposal());
    }
}
