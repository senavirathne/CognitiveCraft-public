package dev.aivillages.core.kernel;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;
import static dev.aivillages.core.kernel.Budgets.Kind.*;
import static dev.aivillages.core.kernel.GatewayPrimitives.Operation.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.*;

final class PlacementProductionTest {
    @Test void identifiedColliderCanLeaveLateInTheOriginalPlacementWindow(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.colliderPresent=true;
        var handle=d.start(PLACE_CRAFTING_TABLE);
        var before=d.usage.snapshot();
        for(int i=0;i<132;i++){
            d.world.tick++;
            var waiting=d.gateway.poll(handle);
            assertFalse(waiting.terminal());assertEquals(0,waiting.committedEffects());
            assertTrue(waiting.resourceReceipts().isEmpty());assertEquals(8,d.world.held);
            assertEquals(waiting,d.gateway.poll(handle));
        }
        assertEquals(1,d.world.placementChecks);
        assertEquals(131,d.world.colliderChecks);
        d.world.colliderPresent=false;d.world.tick++;
        var placed=d.gateway.poll(handle);assertTrue(placed.terminal());assertNull(placed.reason());
        assertEquals(1,placed.committedEffects());assertTrue(d.world.occupied);assertEquals(7,d.world.held);
        assertEquals(2,d.world.placementChecks);assertEquals(132,d.world.colliderChecks);
        var after=d.usage.snapshot();
        assertEquals(133,after.get(ELAPSED_TICKS)-before.get(ELAPSED_TICKS));
        assertEquals(133,after.get(INSTRUCTIONS)-before.get(INSTRUCTIONS));
        assertEquals(2,after.get(ATTEMPTED_EFFECTS)-before.get(ATTEMPTED_EFFECTS));
        assertEquals(2*84+132,after.get(OBSERVATIONS)-before.get(OBSERVATIONS));
        d.receipts.addAll(placed.resourceReceipts());
        assertEquals(1,ResourceDelivery.quantity(d.bound,d.run,d.receipts));
        d.world.tick++;assertEquals(placed,d.gateway.poll(handle));assertEquals(after,d.usage.snapshot());
    }
    @Test void persistentIdentifiedColliderTimesOutWithoutRenewalOrCustodyLoss(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.colliderPresent=true;
        long start=d.world.tick;
        assertEquals(Reason.ACTION_TIMEOUT,d.action(PLACE_CRAFTING_TABLE).reason());
        assertEquals(201,d.world.tick-start);assertEquals(1,d.world.placementChecks);
        assertFalse(d.world.occupied);assertEquals(8,d.world.held);assertEquals(2,d.world.source);
        assertEquals(0,ResourceDelivery.quantity(d.bound,d.run,d.receipts));
    }
    @ParameterizedTest @ValueSource(strings={"source","custody","site","authority","cancel"})
    void clearanceCannotAuthorizeAChangedOrCancelledPlacement(String change){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.colliderPresent=true;
        var handle=d.start(PLACE_CRAFTING_TABLE);d.world.tick++;assertFalse(d.gateway.poll(handle).terminal());
        d.world.tick++;assertFalse(d.gateway.poll(handle).terminal());
        Reason expected=Reason.STALE_OBSERVATION;
        switch(change){
            case "source" -> d.world.source++;
            case "custody" -> d.world.held++;
            case "site" -> d.world.changed=true;
            case "authority" -> {d.world.authorized=false;expected=Reason.AUTHORITY_DENIED;}
            case "cancel" -> {d.gateway.cancel(handle);expected=Reason.CANCELLED;}
        }
        if(expected!=Reason.STALE_OBSERVATION){
            d.world.tick++;assertEquals(expected,d.gateway.poll(handle).reason());
            assertEquals(1,d.world.colliderChecks);
        }
        int held=d.world.held;d.world.colliderPresent=false;d.world.tick++;
        var end=d.gateway.poll(handle);
        assertEquals(expected,end.reason());assertEquals(0,end.committedEffects());assertEquals(held,d.world.held);
        assertFalse(d.world.occupied);assertTrue(end.resourceReceipts().isEmpty());
    }

    @Test void movingColliderAfterWithdrawalWaitsOnTheSameActionAndConsumesOnce(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.placementWaits=5;var handle=d.start(PLACE_CRAFTING_TABLE);
        for(int i=0;i<5;i++){d.world.tick++;var r=d.gateway.poll(handle);assertFalse(r.terminal());assertEquals(0,r.committedEffects());assertTrue(r.resourceReceipts().isEmpty());assertEquals(2,d.world.source);assertEquals(8,d.world.held);assertFalse(d.world.occupied);}
        d.world.tick++;var done=d.gateway.poll(handle);assertNull(done.reason());assertTrue(done.terminal());assertEquals(1,done.committedEffects());
        d.receipts.addAll(done.resourceReceipts());assertEquals(1,ResourceDelivery.quantity(d.bound,d.run,d.receipts));
        d.world.tick++;assertEquals(done,d.gateway.poll(handle));assertEquals(7,d.world.held);assertEquals(2,d.world.source);
    }
    @Test void structuralObservationLetsExplicitMoveLeaveAnOccupiedSite(){
        var d=new PlacementTestSupport.Driver();d.world.observationWaits=4;d.require(d.action(OBSERVE_TABLE_SITE));
        assertEquals(3,d.world.observationWaits);assertEquals(0,d.effects);assertEquals(0,d.world.placementMoves);assertEquals(3,d.world.source);
        d.require(d.action(MOVE_TO_INPUT));d.require(d.action(WITHDRAW_TABLE_ITEM));d.require(d.action(MOVE_TO_PLACEMENT));d.require(d.action(PLACE_CRAFTING_TABLE));
        assertEquals(PlacementTestSupport.TARGET,d.world.reservedSite);assertEquals(2,d.world.placementMoves);assertEquals(2,d.effects);assertEquals(2,d.world.source);assertEquals(7,d.world.held);
    }
    @Test void persistentColliderExhaustsTheExistingBudgetWithoutRefundOrPlacement(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.placementWaits=Integer.MAX_VALUE;
        assertEquals(Reason.BUDGET_EXHAUSTED,d.action(PLACE_CRAFTING_TABLE).reason());assertFalse(d.world.occupied);assertEquals(2,d.world.source);assertEquals(8,d.world.held);assertEquals(1,d.effects);assertEquals(0,ResourceDelivery.quantity(d.bound,d.run,d.receipts));
    }
    @Test void revocationDuringPhysicalWaitStopsTheSameHandle(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.placementWaits=8;var handle=d.start(PLACE_CRAFTING_TABLE);
        d.world.tick++;assertFalse(d.gateway.poll(handle).terminal());d.world.authorized=false;d.world.tick++;
        assertEquals(Reason.AUTHORITY_DENIED,d.gateway.poll(handle).reason());assertEquals(8,d.world.held);assertFalse(d.world.occupied);
    }
    @Test void siteReplacementDuringPhysicalWaitIsStillFenced(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.placementWaits=8;var handle=d.start(PLACE_CRAFTING_TABLE);
        d.world.tick++;assertFalse(d.gateway.poll(handle).terminal());d.world.changed=true;d.world.tick++;
        assertEquals(Reason.STALE_OBSERVATION,d.gateway.poll(handle).reason());assertEquals(8,d.world.held);assertFalse(d.world.occupied);
    }
    @Test void cancellationDuringPhysicalWaitNeverReplaysAfterClearance(){
        var d=new PlacementTestSupport.Driver();d.prepare();d.world.placementWaits=8;var handle=d.start(PLACE_CRAFTING_TABLE);
        d.world.tick++;assertFalse(d.gateway.poll(handle).terminal());assertEquals(Reason.CANCELLED,d.gateway.cancel(handle).reason());
        d.world.placementWaits=0;d.world.tick++;assertEquals(Reason.CANCELLED,d.gateway.poll(handle).reason());assertEquals(8,d.world.held);assertEquals(2,d.world.source);assertFalse(d.world.occupied);
    }
    @Test void actualPairedLineageCompletesOnePlacement(){var d=new PlacementTestSupport.Driver();d.place();assertEquals(2,d.world.source);assertEquals(7,d.world.held);assertTrue(d.world.occupied);assertEquals(2,d.effects);assertEquals(1,ResourceDelivery.quantity(d.bound,d.run,d.receipts));}
    @Test void withdrawalAloneEarnsZero(){var d=new PlacementTestSupport.Driver();d.prepare();assertEquals(0,ResourceDelivery.quantity(d.bound,d.run,d.receipts));assertFalse(ResourceDelivery.completed(d.bound,d.run,List.of(),d.receipts));}
    @Test void oldActorStockIsPreserved(){var d=new PlacementTestSupport.Driver();d.world.held=42;d.place();assertEquals(42,d.world.held);}
    @Test void missingItemHasNoEffect(){var d=new PlacementTestSupport.Driver();d.world.source=0;assertEquals(Reason.RESOURCE_MISSING,d.action(OBSERVE_TABLE_SITE).reason());assertEquals(0,d.effects);assertFalse(d.world.occupied);}
    @Test void unknownSiteHasNoEffect(){var d=new PlacementTestSupport.Driver();d.world.known=false;assertEquals(Reason.STALE_OBSERVATION,d.action(OBSERVE_TABLE_SITE).reason());assertEquals(0,d.effects);}
    @Test void occupiedSiteHasNoEffect(){var d=new PlacementTestSupport.Driver();d.world.occupied=true;assertEquals(Reason.TARGET_INVALID,d.action(OBSERVE_TABLE_SITE).reason());assertEquals(3,d.world.source);}
    @Test void unsupportedSiteHasNoEffect(){var d=new PlacementTestSupport.Driver();d.world.unsupported=true;assertEquals(Reason.TARGET_INVALID,d.action(OBSERVE_TABLE_SITE).reason());assertEquals(0,d.effects);}
    @Test void replacementAfterWithdrawalRetainsActualItem(){var d=new PlacementTestSupport.Driver();d.prepare();d.world.changed=true;assertEquals(Reason.STALE_OBSERVATION,d.action(PLACE_CRAFTING_TABLE).reason());assertEquals(8,d.world.held);assertFalse(d.world.occupied);assertEquals(0,ResourceDelivery.quantity(d.bound,d.run,d.receipts));}
    @Test void revocationAfterWithdrawalHasNoPlacement(){var d=new PlacementTestSupport.Driver();d.prepare();d.world.authorized=false;assertEquals(Reason.AUTHORITY_DENIED,d.action(PLACE_CRAFTING_TABLE).reason());assertEquals(8,d.world.held);}
    @Test void cancellationReleaseNeverRefundsWithdrawal(){var d=new PlacementTestSupport.Driver();d.prepare();d.gateway.releaseRun(d.run);assertEquals(2,d.world.source);assertEquals(8,d.world.held);assertFalse(d.world.occupied);}
    @Test void repeatedPlacementCannotConsumeAgain(){var d=new PlacementTestSupport.Driver();d.place();assertNotNull(d.action(PLACE_CRAFTING_TABLE).reason());assertEquals(7,d.world.held);assertEquals(2,d.effects);}
    @Test void inconsistentNativeEffectCountsButCannotComplete(){var d=new PlacementTestSupport.Driver();d.prepare();d.world.inconsistent=true;assertEquals(Reason.ACTION_FAILED,d.action(PLACE_CRAFTING_TABLE).reason());assertTrue(d.world.occupied);assertEquals(2,d.effects);assertEquals(0,ResourceDelivery.quantity(d.bound,d.run,d.receipts));}
    @Test void identicalReceiptReplayIsIdempotent(){var d=new PlacementTestSupport.Driver();d.place();var receipts=new ArrayList<>(d.receipts);receipts.addAll(d.receipts);assertEquals(1,ResourceDelivery.quantity(d.bound,d.run,receipts));}
    @Test void crossRunEvidenceRejected(){var d=new PlacementTestSupport.Driver();d.place();assertThrows(IllegalArgumentException.class,()->ResourceDelivery.quantity(d.bound,UUID.randomUUID(),d.receipts));}
    @Test void outOfOrderEvidenceRejected(){var d=new PlacementTestSupport.Driver();d.place();var r=new ArrayList<>(d.receipts);Collections.reverse(r);assertThrows(IllegalArgumentException.class,()->ResourceDelivery.quantity(d.bound,d.run,r));}
    @ParameterizedTest @ValueSource(ints={-1,0,2,4,Integer.MAX_VALUE}) void directPlaceIsExactlyOne(int q){assertFalse(CraftingTablePlacement.valid(PlacementTestSupport.bound(q).request()));}
    @Test void newMethodCompilesWithOnlyPlacementPrimitives(){assertInstanceOf(SkillCompiler.Success.class,new SkillCompiler(PlanningGoals.catalog(),GatewayPrimitives.instance(),r->Optional.empty()).compile(PlacementTestSupport.program()));}
    @Test void recipePrimitiveCannotEnterPlacement(){assertInstanceOf(SkillCompiler.Failure.class,new SkillCompiler(PlanningGoals.catalog(),GatewayPrimitives.instance(),r->Optional.empty()).compile(PlacementTestSupport.program().replace(PLACE_CRAFTING_TABLE.signature().id(),CRAFT_CRAFTING_TABLE.signature().id())));}
    @Test void facilityAndItemProjectionsCannotCycle(){var source=new ContainerValue(PlacementTestSupport.SOURCE);var root=new CapabilityRequest(WoodenAxeProduction.ID,Map.of("actor",new ActorValue(PlacementTestSupport.ACTOR),"source",source,"destination",source,"table",new FacilityValue(PlacementTestSupport.TARGET),"amount",new IntValue(1)));assertEquals(CraftingTableProduction.ID,FacilityPrerequisites.item(root).capability());assertFalse(FacilityPrerequisites.item(root).arguments().containsKey("table"));assertEquals(CraftingTablePlacement.ID,FacilityPrerequisites.placement(root).capability());}
}
