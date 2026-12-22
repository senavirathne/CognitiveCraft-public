package dev.aivillages.core.kernel;

import java.util.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static dev.aivillages.core.kernel.OakLogTestSupport.*;
import static dev.aivillages.core.kernel.GatewayPrimitives.Operation.*;
import static dev.aivillages.core.kernel.Outcomes.Reason;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.SurvivalGateway.*;
import static org.junit.jupiter.api.Assertions.*;

class OakLogGatewayTest {
    @ParameterizedTest @ValueSource(ints={1,4,7}) void exactAcquisitionKeepsPreloadedAndUnrelatedStock(int quantity) {
        var s=new GatewayScene(quantity,5,9); UUID foreign=UUID.randomUUID();
        s.world.drops.put(foreign,new ItemDropState(ObservationStatus.PRESENT,new Cell(ACTOR.dimension(),4,0,0),17));
        for(int i=0;i<quantity;i++)s.deliverOne();
        assertEquals(5,s.world.actorLogs);assertEquals(9+quantity,s.world.chestLogs);
        assertEquals(quantity,s.world.harvests);assertEquals(quantity,s.world.pickups);assertEquals(quantity,s.world.transfers);
        assertEquals(17,s.world.drops.get(foreign).quantity());
        assertTrue(OakLogDelivery.completed(s.request,s.run,s.receipts));
        assertTrue(s.world.moves>0);assertTrue(s.budget.snapshot().get(Budgets.Kind.ELAPSED_TICKS)>=60L*quantity);
    }
    @Test void timedHarvestCancellationAndRevocationStopBeforeMutation() {
        var s=new GatewayScene(1,0,0);assertNull(s.action(APPROACH_OAK_LOG).reason());
        var h=s.start(HARVEST_NEXT_OAK_LOG);var first=s.gateway.poll(h);assertFalse(first.terminal());
        s.world.tick+=59;assertFalse(s.gateway.poll(h).terminal());assertEquals(0,s.world.harvests);
        s.world.authorized=false;s.world.tick++;assertEquals(Reason.AUTHORITY_DENIED,s.gateway.poll(h).reason());
        assertEquals(0,s.world.harvests);assertEquals(0,s.world.transfers);
        var cancelled=new GatewayScene(1,0,0);cancelled.action(APPROACH_OAK_LOG);var c=cancelled.start(HARVEST_NEXT_OAK_LOG);
        cancelled.gateway.poll(c);assertEquals(Reason.CANCELLED,cancelled.gateway.cancel(c).reason());
        cancelled.world.tick+=100;assertEquals(0,cancelled.gateway.poll(c).committedEffects());
    }
    @Test void scatteredOwnedDropIsApproachedWithoutSelectingForeignStockOrAddingCredit() {
        var s=new GatewayScene(1,0,0);s.action(APPROACH_OAK_LOG);s.action(HARVEST_NEXT_OAK_LOG);
        UUID owned=s.world.drops.keySet().iterator().next(),foreign=UUID.randomUUID();
        s.world.drops.put(owned,new ItemDropState(ObservationStatus.PRESENT,new Cell(ACTOR.dimension(),10,0,0),1));
        s.world.drops.put(foreign,new ItemDropState(ObservationStatus.PRESENT,new Cell(ACTOR.dimension(),0,0,0),17));
        assertNull(s.action(APPROACH_OAK_LOG).reason());assertEquals(9,s.world.actorPosition.x());
        assertEquals(1,s.receipts.size());assertEquals(0,s.world.pickups);assertEquals(0,s.world.actorLogs);
        assertNull(s.action(PICKUP_TRACKED_OAK_LOGS).reason());
        assertEquals(1,s.world.actorLogs);assertEquals(17,s.world.drops.get(foreign).quantity());
        assertFalse(OakLogDelivery.completed(s.request,s.run,s.receipts));
    }
    @Test void staleOwnedDropStopsItsNavigationAndTerminalPollsCannotMoveAgain() {
        var s=new GatewayScene(1,0,0);s.action(APPROACH_OAK_LOG);s.action(HARVEST_NEXT_OAK_LOG);
        UUID owned=s.world.drops.keySet().iterator().next();
        s.world.drops.put(owned,new ItemDropState(ObservationStatus.PRESENT,new Cell(ACTOR.dimension(),10,0,0),1));
        int stopped=s.world.stops;var action=s.start(APPROACH_OAK_LOG);
        assertFalse(s.gateway.poll(action).terminal());s.world.drops.remove(owned);s.world.tick++;
        assertEquals(Reason.STALE_OBSERVATION,s.gateway.poll(action).reason());
        assertEquals(stopped+1,s.world.stops);int moves=s.world.moves;s.world.tick++;
        assertEquals(Reason.STALE_OBSERVATION,s.gateway.poll(action).reason());
        assertEquals(moves,s.world.moves);assertEquals(stopped+1,s.world.stops);
        assertEquals(1,s.receipts.size());assertEquals(0,s.world.pickups);assertEquals(0,s.world.actorLogs);
    }
    @Test void fullDestinationOrActorPreventsHarvestAndUnreachableRouteHasNoEffects() {
        for(boolean actor:List.of(true,false)) {
            var s=new GatewayScene(1,0,0);if(actor)s.world.actorCapacity=0;else s.world.capacity=0;
            s.action(APPROACH_OAK_LOG);assertEquals(Reason.TARGET_UNAVAILABLE,s.action(HARVEST_NEXT_OAK_LOG).reason());
            assertEquals(0,s.world.harvests);
        }
        var s=new GatewayScene(1,0,0);s.world.unreachable=true;
        assertEquals(Reason.TARGET_UNAVAILABLE,s.action(APPROACH_OAK_LOG).reason());assertEquals(0,s.world.harvests);
    }
    @Test void inventoryOrDropReplacementRefusesPickupAndDepositCredit() {
        var s=new GatewayScene(1,0,0);s.action(APPROACH_OAK_LOG);s.action(HARVEST_NEXT_OAK_LOG);s.world.actorLogs=1;
        assertEquals(Reason.STALE_OBSERVATION,s.action(PICKUP_TRACKED_OAK_LOGS).reason());assertEquals(0,s.world.pickups);
        var t=new GatewayScene(1,0,0);t.action(APPROACH_OAK_LOG);t.action(HARVEST_NEXT_OAK_LOG);
        UUID drop=t.world.drops.keySet().iterator().next();var old=t.world.drops.get(drop);
        t.world.drops.put(drop,new ItemDropState(old.status(),old.cell(),2));
        assertEquals(Reason.STALE_OBSERVATION,t.action(PICKUP_TRACKED_OAK_LOGS).reason());assertEquals(0,t.world.transfers);
    }
    @Test void noStandingOakCannotBeReplacedByPreloadedInventoryAndWheatPrimitiveIsInvalid() {
        var s=new GatewayScene(1,4,6);s.world.logs.clear();
        assertEquals(Reason.RESOURCE_MISSING,s.action(APPROACH_OAK_LOG).reason());
        assertEquals(Reason.RESOURCE_MISSING,s.action(TRANSFER_OAK_LOGS).reason());
        assertEquals(Reason.REQUEST_INVALID,s.action(HARVEST_NEXT_WHEAT).reason());
        assertEquals(6,s.world.chestLogs);assertFalse(OakLogDelivery.completed(s.request,s.run,s.receipts));
    }
    @Test void aMoveThatArrivesOnExactlyItsTravelAllowanceSucceeds() {
        // The approach walks three blocks to the log; arrival is confirmed on a motionless poll.
        var exact=new GatewayScene(1,0,0);exact.world.settleOnArrival=true;
        exact.budget.debit(Budgets.Kind.TRAVEL_BLOCKS,exact.budget.remaining(Budgets.Kind.TRAVEL_BLOCKS)-3);
        assertNull(exact.action(APPROACH_OAK_LOG).reason());
        assertEquals(0,exact.budget.remaining(Budgets.Kind.TRAVEL_BLOCKS));
        var short_=new GatewayScene(1,0,0);short_.world.settleOnArrival=true;
        short_.budget.debit(Budgets.Kind.TRAVEL_BLOCKS,short_.budget.remaining(Budgets.Kind.TRAVEL_BLOCKS)-2);
        assertEquals(Reason.BUDGET_EXHAUSTED,short_.action(APPROACH_OAK_LOG).reason());
        assertEquals(0,short_.budget.remaining(Budgets.Kind.TRAVEL_BLOCKS));
        assertEquals(2,short_.world.moves);
        assertEquals(Reason.BUDGET_EXHAUSTED,short_.action(APPROACH_OAK_LOG).reason());
        assertEquals(2,short_.world.moves);
    }
    @ParameterizedTest @ValueSource(ints={2,3})
    void asynchronousMovementCannotOutrunTheRemainingAllowance(int blocks) {
        var s=new GatewayScene(1,0,0);
        s.world.nativeWalking=true;
        var travel=Budgets.Kind.TRAVEL_BLOCKS;
        s.budget.debit(travel,s.budget.remaining(travel)-blocks);
        var move=s.start(APPROACH_OAK_LOG);
        assertFalse(s.gateway.poll(move).terminal());
        // The dispatcher waits for a journal acknowledgement. Native physics and
        // the ordinary per-tick gateway sweep continue without additional polls.
        for(int i=0;i<8;i++) {
            s.world.nativeTick();
            s.gateway.tick();
            s.gateway.tick();
        }
        assertEquals(blocks,s.world.actorPosition.x());
        assertEquals(0,s.world.pending);
        assertEquals(0,s.budget.remaining(travel));
        assertEquals(1,s.world.moves);
        var result=s.gateway.poll(move);
        assertTrue(result.terminal());
        assertEquals(blocks==3 ? null : Reason.BUDGET_EXHAUSTED,result.reason());
        assertEquals(8,s.budget.snapshot().get(Budgets.Kind.ELAPSED_TICKS));
        assertEquals(0,result.committedEffects());
        assertFalse(s.world.walking);
        assertEquals(result,s.gateway.poll(move));
        assertEquals(0,s.budget.remaining(travel));
    }
    @Test void cancellationCannotEraseAnObservedCrossingOrBillALaterOwner() {
        var s=new GatewayScene(1,0,0);
        s.world.nativeWalking=true;
        var travel=Budgets.Kind.TRAVEL_BLOCKS;
        long before=s.budget.remaining(travel);
        var move=s.start(APPROACH_OAK_LOG);
        assertFalse(s.gateway.poll(move).terminal());
        s.world.nativeTick();
        s.gateway.tick();
        assertEquals(Reason.CANCELLED,s.gateway.cancel(move).reason());
        s.world.held=UUID.randomUUID();
        s.world.nativeTick();
        s.gateway.tick();
        assertEquals(1,s.world.actorPosition.x());
        assertEquals(before-1,s.budget.remaining(travel));
        assertEquals(0,s.world.pending);
    }
    @Test void exhaustedAllowanceIsNotRefilledByFailedActionOrNewHandle() {
        var s=new GatewayScene(1,0,0);
        s.budget.debit(Budgets.Kind.OBSERVATIONS,4096);
        assertEquals(Reason.BUDGET_EXHAUSTED,s.action(APPROACH_OAK_LOG).reason());
        assertEquals(Reason.BUDGET_EXHAUSTED,s.action(APPROACH_OAK_LOG).reason());
        assertEquals(4096,s.budget.snapshot().get(Budgets.Kind.OBSERVATIONS));assertEquals(0,s.world.harvests);
    }
}
