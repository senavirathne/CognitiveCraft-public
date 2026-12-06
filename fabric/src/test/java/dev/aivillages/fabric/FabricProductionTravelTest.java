package dev.aivillages.fabric;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.*;
import dev.aivillages.core.kernel.production.RecipeChoice.ItemKey;
import dev.aivillages.core.kernel.production.planning.*;
import dev.aivillages.core.kernel.production.planning.PlanningModel.*;
import static org.junit.jupiter.api.Assertions.*;

class FabricProductionTravelTest {
    private static ContainerRef at(int x,int y,int z){return new ContainerRef("minecraft:overworld",x,y,z);}
    private static ItemKey item(String name){return new ItemKey("minecraft:"+name,"{}");}
    private static RecipeProfile profile(CapabilityId legacy,List<ItemKey> inputs,ItemKey output,long travel) {
        var id=new CapabilityId(legacy.name(),2);var semantic=RecipeTransaction.fingerprint("fixture:cost:"+legacy);
        return new RecipeProfile(RecipeProduction.of(legacy).recipe(),id,inputs.stream().map(List::of).toList(),output,
                semantic,new MethodPin(id,RecipeTransaction.fingerprint("fixture:method:"+legacy),semantic,true),
                FabricProductionTravel.recipeQuote(travel));
    }
    @Test void actualThreeLogProjectionFitsOriginalLimitsWithoutTreatingSearchBoundsAsWalking() {
        // Projection-only compatibility: no Job, method admission, native effect or saved proof is manufactured.
        var source=at(70,208,69);var start=at(70,208,68);var destination=at(77,208,71);
        var site=new FacilityRef("minecraft:overworld",71,208,69);
        var logs=List.of(at(68,208,65),at(69,208,65),at(70,208,65));
        var area=new Cuboid(source.dimension(),66,207,65,74,209,73);
        var actor=new ActorRef(UUID.randomUUID(),UUID.randomUUID(),source.dimension());
        UUID world=UUID.randomUUID(),principal=UUID.randomUUID(),root=UUID.randomUUID();
        var context=new TrustedContext(new PrincipalRef(principal),new ScopeRef(world,principal));
        var limits=OakPlankProduction.executionLimits(1000).total();
        var original=new java.util.EnumMap<Counter,Long>(PlanningModel.zeroCounts());
        original.put(Counter.TRAVEL,limits.maximum(Budgets.Kind.TRAVEL_BLOCKS));
        original.put(Counter.EFFECTS,limits.maximum(Budgets.Kind.ATTEMPTED_EFFECTS));
        original.put(Counter.ELAPSED_TICKS,limits.maximum(Budgets.Kind.ELAPSED_TICKS));
        var budget=new Budget(original,PlanningModel.zeroCounts(),limits.deadlineEpochMillis());
        var log=item("oak_log");var plank=item("oak_planks");var stick=item("stick");var table=item("crafting_table");var axe=item("wooden_axe");
        long ordinary=FabricProductionTravel.recipe(start,source,source,null,site);
        var recipes=List.of(profile(OakPlankProduction.ID,List.of(log),plank,ordinary),
                profile(StickProduction.ID,List.of(plank,plank),stick,ordinary),
                profile(CraftingTableProduction.ID,List.of(plank,plank,plank,plank),table,ordinary),
                profile(WoodenAxeProduction.ID,List.of(plank,plank,plank,stick,stick),axe,
                        FabricProductionTravel.recipe(start,source,destination,site,site)));
        var method=new MethodPin(OakLogDelivery.ID,RecipeTransaction.fingerprint("fixture:log-method"),RecipeTransaction.fingerprint("fixture:log"),true);
        long travel=FabricProductionTravel.acquisition(start,source,logs);
        var acquisition=new Acquisition("observed-logs",area,log,3,Availability.PRESENT,true,true,method,FabricProductionTravel.acquisitionQuote(travel));
        var placement=new MethodPin(CraftingTablePlacement.ID,RecipeTransaction.fingerprint("fixture:place"),RecipeTransaction.fingerprint("fixture:site"),true);
        long placing=FabricProductionTravel.placement(start,source,site);
        var facility=new Facility(site,Availability.ABSENT,true,true,"",true,0,placement,FabricProductionTravel.placementQuote(placing));
        var policy=new Policy(actor,Set.of(actor),Set.of(source),Set.of(destination),Set.of(area),source,site,true,false,0,16);
        var goal=new Goal(Mode.MAKE_NEW,axe,1,destination,policy);
        var snapshot=new Snapshot(PlanningModel.SCHEMA,world,root,1,context,new Owner(principal,actor,0,true,false,false,false),
                goal,destination,0,budget,1000,0,List.of(),List.of(acquisition),recipes,facility,List.of(),
                Set.of(Kind.PRODUCE,Kind.ACQUIRE,Kind.PLACE_TABLE),List.of(),true,false,0);
        var analysis=new StaticProductionPlanner().analyse(snapshot,1,8);
        assertEquals(Feasibility.FEASIBLE,analysis.feasibility(),analysis.reason());
        assertEquals(8,PlanningCoordinator.remainingSegments(snapshot,analysis.plan(),1));
        assertEquals(128,limits.maximum(Budgets.Kind.TRAVEL_BLOCKS));assertEquals(1800,limits.maximum(Budgets.Kind.ELAPSED_TICKS));
        assertTrue(budget.fits(analysis.allowance()));assertEquals(3,analysis.residual().get(plank));assertEquals(2,analysis.residual().get(stick));
    }
    @Test void acquisitionQuotesActualTargetsAndTheReturnLegWithoutChargingEmptySearchCells() {
        var source=at(70,208,69);var start=at(70,208,68);
        var logs=List.of(at(68,208,65),at(69,208,65),at(70,208,65));
        assertEquals(17,FabricProductionTravel.acquisition(start,source,logs));
        assertEquals(17,FabricProductionTravel.acquisition(at(68,208,67),source,logs));
        assertTrue(FabricProductionTravel.acquisition(at(80,208,78),source,logs)>17);
        assertEquals(13,FabricProductionTravel.acquisition(start,source,List.of(at(70,208,65))));
    }
    @Test void recipeQuotesIncludeFutureBatchAndPlacementEndpointsAndTheRequiredFacilityLeg() {
        var source=at(70,208,69);var start=at(70,208,68);var destination=at(77,208,71);
        var site=new FacilityRef("minecraft:overworld",71,208,69);
        assertEquals(6,FabricProductionTravel.recipe(start,source,source,null,site));
        assertEquals(23,FabricProductionTravel.recipe(start,source,destination,site,site));
        assertEquals(23,FabricProductionTravel.recipe(at(77,208,73),source,destination,site,site));
        assertTrue(FabricProductionTravel.recipe(at(90,208,90),source,destination,site,site)>23);
        assertEquals(12,FabricProductionTravel.placement(start,source,site));
    }
    @Test void missingTargetsAndCrossDimensionQuotesDoNotAdvertiseAUsableRoute() {
        assertThrows(IllegalArgumentException.class,()->FabricProductionTravel.acquisition(at(0,0,0),at(1,0,0),List.of()));
        assertThrows(IllegalArgumentException.class,()->FabricProductionTravel.recipe(at(0,0,0),at(1,0,0),
                new ContainerRef("minecraft:the_nether",1,0,0),null,null));
    }
    @Test void singleBatchReservesActualApproachSidesWithinTheOriginalTravelLimit() {
        var start=at(328,208,67);var source=at(326,208,66);var destination=at(329,208,66);
        assertEquals(11,FabricProductionTravel.recipe(start,source,destination,null,null));
        long quoted=FabricProductionTravel.singleBatchInputAndDelivery(start,source,destination);
        assertEquals(21,quoted);
        assertTrue(quoted<=OakPlankProduction.executionLimits(1000).total().maximum(Budgets.Kind.TRAVEL_BLOCKS));
    }
    @Test void fourBatchesAtAnExistingTableCanFitTheUnchangedTravelAllowance() {
        var start=at(80,208,67);var source=at(68,208,72);var destination=at(76,208,70);
        var table=new FacilityRef("minecraft:overworld",79,208,74);
        assertTrue(4*FabricProductionTravel.recipe(start,source,destination,table,table)>128);
        assertEquals(31,FabricProductionTravel.existingTableOnClearFloor(start,source,destination,table));
        assertTrue(4*FabricProductionTravel.existingTableOnClearFloor(start,source,destination,table)<=128);
    }
    @Test void originalGatheringRouteAtTheDiagonalSiteFitsTheElapsedAllowanceOnClearFloor() {
        var start=at(70,208,68);
        var source=at(70,208,69);
        var destination=at(77,208,71);
        var site=new FacilityRef(source.dimension(),71,208,68);
        var logs=List.of(at(68,208,67),at(69,208,67),at(70,208,66));
        long acquisition=FabricProductionTravel.acquisition(start,source,logs);
        long inPlace=FabricProductionTravel.recipe(start,source,source,null,site);
        long placement=FabricProductionTravel.placement(start,source,site);
        long priorTicks=3*FabricProductionTravel.acquisitionQuote(acquisition).ticks()+5*FabricProductionTravel.recipeQuote(inPlace).ticks()
                +FabricProductionTravel.placementQuote(placement).ticks();
        long unchanged=OakPlankProduction.executionLimits(1000).total().maximum(Budgets.Kind.ELAPSED_TICKS);
        assertEquals(1800,unchanged);
        long observedFloorQuote=FabricProductionTravel.existingTableOnClearFloor(start,source,destination,site);
        assertTrue(priorTicks+FabricProductionTravel.recipeQuote(observedFloorQuote).ticks()<=unchanged);
    }
    @Test void theApproachChargesOnlyTheWalkBeyondTheWorkSiteReserve() {
        var source=at(70,208,69);
        assertEquals(0,FabricProductionTravel.approach(at(72,208,71),source));
        assertEquals(2,FabricProductionTravel.approach(at(67,208,65),source));
        assertEquals(4,FabricProductionTravel.approach(at(76,208,72),source));
    }
    @Test void aHeldCitizenCanPlanTheAxeFromEveryObservedStartAndSite() {
        // J06 attempts 8 and 9: quotes taken from where a held citizen stood exceeded 1800 ticks, so the goal never started.
        // Each row is a citizen position and the approved site resolved nearest to it, as CI observed them.
        var source=at(70,208,69);var destination=at(77,208,71);
        var logs=List.of(at(68,208,67),at(69,208,67),at(70,208,66));
        int[][] observed={{71,208,66,71,70},{70,209,66,69,68},{67,208,65,69,70},{76,208,72,71,69},{70,208,67,69,70}};
        for(int[] row:observed) {
            var start=at(row[0],row[1],row[2]);var site=new FacilityRef(source.dimension(),row[3],208,row[4]);
            var analysis=new StaticProductionPlanner().analyse(workSitePlan(start,source,destination,site,logs),1,8);
            assertEquals(Feasibility.FEASIBLE,analysis.feasibility(),start+" "+site+" "+analysis.reason());
        }
    }
    @Test void aCitizenThatWanderedBeforeItsJobHeldItStillFitsTheAxeBudget() {
        // J06 attempt 11: the citizen wandered 11 blocks from the source chest before the job held it.
        // The old quotes reserved 1768 of 1800 ticks before any walk, so the goal never started.
        var source=at(70,208,69);var destination=at(77,208,71);
        var logs=List.of(at(68,208,67),at(69,208,67),at(70,208,66));
        var site=new FacilityRef(source.dimension(),71,208,68);
        for(var start:List.of(at(77,208,65),at(67,208,73),at(77,208,73),at(67,208,65))) {
            var analysis=new StaticProductionPlanner().analyse(workSitePlan(start,source,destination,site,logs),1,8);
            assertEquals(Feasibility.FEASIBLE,analysis.feasibility(),start+" "+analysis.reason());
        }
    }
    @Test void quotesCoverTheWorstStepsObservedInJ06() {
        // Worst native use per step kind across J06 attempts 10 and 11 (all cohorts): {quoted travel, used ticks}.
        long[][] recipes={{6,30},{6,36},{16,82},{23,67}};
        for(long[] row:recipes)assertTrue(FabricProductionTravel.recipeQuote(row[0]).ticks()>=row[1]*3/2,"recipe "+row[0]);
        assertTrue(3*FabricProductionTravel.recipeQuote(6).ticks()>=92*3/2,"three grouped plank batches");
        assertTrue(FabricProductionTravel.placementQuote(14).ticks()>=42*3/2,"placement");
        assertTrue(FabricProductionTravel.acquisitionQuote(13).ticks()>=191,"log delivery");
    }
    private static Snapshot workSitePlan(ContainerRef start,ContainerRef source,ContainerRef destination,FacilityRef site,List<ContainerRef> logs) {
        var area=new Cuboid(source.dimension(),66,207,65,74,209,73);
        var actor=new ActorRef(UUID.randomUUID(),UUID.randomUUID(),source.dimension());
        UUID world=UUID.randomUUID(),principal=UUID.randomUUID(),root=UUID.randomUUID();
        var context=new TrustedContext(new PrincipalRef(principal),new ScopeRef(world,principal));
        var limits=OakPlankProduction.executionLimits(1000).total();
        var original=new java.util.EnumMap<Counter,Long>(PlanningModel.zeroCounts());
        original.put(Counter.TRAVEL,limits.maximum(Budgets.Kind.TRAVEL_BLOCKS));
        original.put(Counter.EFFECTS,limits.maximum(Budgets.Kind.ATTEMPTED_EFFECTS));
        original.put(Counter.ELAPSED_TICKS,limits.maximum(Budgets.Kind.ELAPSED_TICKS));
        var budget=new Budget(original,PlanningModel.zeroCounts(),limits.deadlineEpochMillis());
        var log=item("oak_log");var plank=item("oak_planks");var stick=item("stick");var table=item("crafting_table");var axe=item("wooden_axe");
        long inPlace=FabricProductionTravel.recipe(source,source,source,null,site);
        var recipes=List.of(profile(OakPlankProduction.ID,List.of(log),plank,inPlace),
                profile(StickProduction.ID,List.of(plank,plank),stick,inPlace),
                profile(CraftingTableProduction.ID,List.of(plank,plank,plank,plank),table,inPlace),
                profile(WoodenAxeProduction.ID,List.of(plank,plank,plank,stick,stick),axe,
                        FabricProductionTravel.existingTableOnClearFloor(source,source,destination,site)));
        var method=new MethodPin(OakLogDelivery.ID,RecipeTransaction.fingerprint("fixture:log-method"),RecipeTransaction.fingerprint("fixture:log"),true);
        long travel=FabricProductionTravel.acquisition(source,source,logs);
        var acquisition=new Acquisition("observed-logs",area,log,3,Availability.PRESENT,true,true,method,FabricProductionTravel.acquisitionQuote(travel));
        var placement=new MethodPin(CraftingTablePlacement.ID,RecipeTransaction.fingerprint("fixture:place"),RecipeTransaction.fingerprint("fixture:site"),true);
        long placing=FabricProductionTravel.placement(source,source,site);
        var facility=new Facility(site,Availability.ABSENT,true,true,"",true,0,placement,FabricProductionTravel.placementQuote(placing));
        var policy=new Policy(actor,Set.of(actor),Set.of(source),Set.of(destination),Set.of(area),source,site,true,false,0,16);
        long walk=FabricProductionTravel.approach(start,source);
        return new Snapshot(PlanningModel.SCHEMA,world,root,1,context,new Owner(principal,actor,0,true,false,false,false),
                new Goal(Mode.MAKE_NEW,axe,1,destination,policy),destination,0,budget,1000,0,List.of(),List.of(acquisition),recipes,facility,List.of(),
                Set.of(Kind.PRODUCE,Kind.ACQUIRE,Kind.PLACE_TABLE),List.of(),true,false,0,FabricProductionTravel.approachQuote(walk));
    }
    @Test void largeBirchGoalQuotesFourNativeGroupsWithoutChangingTheOriginalCounter() {
        var start=at(80,208,67);var source=at(68,208,72);var destination=at(76,208,70);
        var actor=new ActorRef(UUID.randomUUID(),UUID.randomUUID(),source.dimension());
        UUID world=UUID.randomUUID(),principal=UUID.randomUUID(),root=UUID.randomUUID();
        var context=new TrustedContext(new PrincipalRef(principal),new ScopeRef(world,principal));
        var original=new java.util.EnumMap<Counter,Long>(PlanningModel.zeroCounts());
        original.put(Counter.TRAVEL,128L);original.put(Counter.EFFECTS,64L);original.put(Counter.ELAPSED_TICKS,1800L);
        var budget=new Budget(original,PlanningModel.zeroCounts(),100_000);
        var log=item("birch_log");var planks=item("birch_planks");
        var policy=new Policy(actor,Set.of(actor),Set.of(source),Set.of(destination),Set.of(),source,null,false,false,0,16,false,true);
        var snapshot=new Snapshot(PlanningModel.SCHEMA,world,root,1,context,new Owner(principal,actor,0,true,false,false,false),
                new Goal(Mode.MAKE_NEW,planks,63,destination,policy),destination,0,budget,1000,0,
                List.of(new Stock("source:26",new Location(source,null,26),log,16,16,0,null,List.of(),Eligibility.NONE,
                        Availability.PRESENT,true,true,10,1)),List.of(),
                List.of(profile(BirchPlankProduction.ID,List.of(log),planks,FabricProductionTravel.recipe(start,source,destination,null,null))),
                null,List.of(),Set.of(Kind.PRODUCE),List.of(),true,false,0);
        var decision=new PlanningCoordinator().nextActivity(snapshot,null,Memory.empty(),1,8,true);
        assertEquals(Feasibility.FEASIBLE,decision.analysis().feasibility(),decision.blocker());
        assertEquals(4,PlanningCoordinator.remainingSegments(snapshot,decision.analysis().plan(),1));
        assertEquals(4,decision.neededChoice().batches());
        var choice=PlanningChoiceBuilder.build(snapshot,decision.neededChoice()).choice();
        assertTrue(choice.groupedPlanks());
        assertEquals(16,choice.phaseDelivery(0));
        assertEquals(4,choice.phaseBatches(0).size());
        assertEquals(128,budget.remaining(Counter.TRAVEL));
    }
}
