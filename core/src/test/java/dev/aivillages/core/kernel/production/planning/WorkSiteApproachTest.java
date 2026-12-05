package dev.aivillages.core.kernel.production.planning;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.production.planning.PlanningModel.*;
import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

/** J06 attempt 9: each step was quoted from where a held citizen stood, so a far citizen never fit the goal budget. */
final class WorkSiteApproachTest {
    final StaticProductionPlanner planner=new StaticProductionPlanner();
    final Cost walk=new Cost(5,0,30);

    static PlannerFixtures stocked(){return new PlannerFixtures().logs(3);}

    @Test void theWalkToTheWorkSiteIsChargedOncePerPlan() {
        var still=planner.analyse(stocked().snapshot()).allowance();
        var away=stocked();away.approach=walk;
        assertEquals(still.plus(walk),planner.analyse(away.snapshot()).allowance());
    }

    @Test void thePlanMustFitTheBudgetIncludingTheWalk() {
        long ticks=planner.analyse(stocked().snapshot()).allowance().ticks()+walk.ticks();
        var fits=stocked();fits.approach=walk;fits.budget=PlannerFixtures.budget(10000,10000,ticks,4,4,2,100000);
        assertEquals(Feasibility.FEASIBLE,planner.analyse(fits.snapshot()).feasibility());
        var over=stocked();over.approach=walk;over.budget=PlannerFixtures.budget(10000,10000,ticks-1,4,4,2,100000);
        assertEquals(Feasibility.INFEASIBLE,planner.analyse(over.snapshot()).feasibility());
    }

    @Test void revalidationChargesTheWalkFromTheCurrentPosition() {
        var f=stocked();
        var plan=planner.analyse(f.snapshot()).plan();
        f.approach=walk;
        assertEquals(planner.analyse(stocked().snapshot()).allowance().plus(walk),planner.revalidate(f.snapshot(),plan).allowance());
    }

    @Test void theNextStepCarriesTheWalk() {
        var still=new PlanningCoordinator().next(new PlannerFixtures().logSource(3).snapshot(),null,Memory.empty()).proposal().requestedAllowance();
        var away=new PlannerFixtures().logSource(3);away.approach=walk;
        var moved=new PlanningCoordinator().next(away.snapshot(),null,Memory.empty()).proposal().requestedAllowance();
        assertEquals(still.get(Counter.TRAVEL)+walk.travel(),moved.get(Counter.TRAVEL));
        assertEquals(still.get(Counter.ELAPSED_TICKS)+walk.ticks(),moved.get(Counter.ELAPSED_TICKS));
        assertEquals(still.get(Counter.EFFECTS),moved.get(Counter.EFFECTS));
    }

    @Test void aMovedCitizenIsARelevantChange() {
        var away=stocked();away.approach=walk;
        assertNotEquals(PlanningCoordinator.observationStamp(stocked().snapshot()),PlanningCoordinator.observationStamp(away.snapshot()));
    }
}
