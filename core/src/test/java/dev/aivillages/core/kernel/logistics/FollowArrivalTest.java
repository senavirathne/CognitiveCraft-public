package dev.aivillages.core.kernel.logistics;

import dev.aivillages.core.kernel.logistics.MobilityPolicy.Actor;
import dev.aivillages.core.kernel.logistics.MobilityPolicy.Point;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.logistics.FollowState.Action;
import static dev.aivillages.core.kernel.logistics.FollowState.Reason;
import static org.junit.jupiter.api.Assertions.*;

final class FollowArrivalTest {
    private final Actor actor = new Actor(UUID.randomUUID(), UUID.randomUUID(), UUID.randomUUID(),
            UUID.randomUUID(), 1, 2, "minecraft:overworld");

    @Test void diagonalApproachOutsideTheBandMustLeaveTheCompletedNavigationCell() {
        for (int sign : new int[]{1, -1}) {
            var feet = new Point(actor.dimension(), sign * 6.909852866944621, 201, sign * 7.898561674644491);
            var player = new Point(actor.dimension(), sign * 3.5795203930131385, 201, sign * 5.518442047658427);
            var follow = FollowPolicy.start(UUID.randomUUID(), actor, feet, player, 10, 610, 128);
            assertTrue(feet.distance(player) > 4);
            var facts = new FollowPolicy.Facts(10, actor, feet, actor.principal(), player,
                    true, true, true, true, false, 610, 128, true);
            var move = follow.advance(facts);
            assertEquals(Action.MOVE_PROPOSAL, move.action());
            var next = move.proposal();
            assertTrue(Math.floor(next.x()) != Math.floor(feet.x()) || Math.floor(next.z()) != Math.floor(feet.z()));
            assertTrue(next.distance(player) >= 2 && next.distance(player) <= 4);
            assertTrue(feet.distance(next) <= FollowPolicy.LOOKAHEAD);
            var tight = FollowPolicy.start(UUID.randomUUID(), actor, feet, player, 10, 610, .25);
            var limited = tight.advance(facts);
            assertTrue(feet.distance(limited.proposal()) <= .25 + 1e-9);
            assertEquals(610, tight.goal().deadline());
        }
    }

    @Test void proposalsRespectTheActualCoordinateDistanceAtWorldScale() {
        // D07-GT01 tick 247. Adding an eight-block displacement rounded both coordinates outwards.
        for (int sign : new int[]{1, -1}) {
            var feet = new Point(actor.dimension(), sign * 10967752.313732127, 8, sign * 9994277.203824438);
            var player = new Point(actor.dimension(), sign * 10967757.5, 8, sign * 9994290.5);
            for (double remaining : new double[]{128, 7.125, 2.5, .25}) {
                var follow = FollowPolicy.start(UUID.randomUUID(), actor, feet, player, 247, 1217, remaining);
                var state = follow.advance(new FollowPolicy.Facts(247, actor, feet, actor.principal(), player,
                        true, true, true, true, false, 1217, remaining, true));
                assertEquals(Action.MOVE_PROPOSAL, state.action());
                double length = feet.distance(state.proposal());
                double allowed = Math.min(FollowPolicy.LOOKAHEAD, remaining);
                assertTrue(length <= allowed, "Proposal distance " + length + " exceeds " + allowed);
                assertTrue(length >= allowed - 1e-7);
                assertTrue(state.proposal().distance(player) < feet.distance(player));
                assertEquals(remaining, follow.remainingTravel());
            }
        }
    }

    @Test void anAirborneHandoverStillObservesTheOwnerAndAllStopConditions() {
        var feet = new Point(actor.dimension(), 6.827298849157572, 202.17675927506423, 9.571415508469878);
        var target = new Point(actor.dimension(), 2.5, 201, 10.5);
        var follow = FollowPolicy.start(UUID.randomUUID(),actor,feet,target,2364,2964,64);
        var first = new FollowPolicy.Facts(2364,actor,feet,actor.principal(),target,
                true,true,true,true,false,2964,64,true);
        var waiting = follow.advance(first,false);
        assertEquals(Action.WAIT, waiting.action());
        assertEquals(0, waiting.repaths());
        assertSame(waiting, follow.advance(first,true));
        var disconnected = new FollowPolicy.Facts(2365,actor,feet,actor.principal(),target,
                false,true,true,true,false,2964,64,true);
        assertEquals(Reason.DISCONNECTED, follow.advance(disconnected,false).reason());
        var revoked = new FollowPolicy.Facts(2366,actor,feet,actor.principal(),target,
                true,true,true,false,false,2964,64,true);
        assertEquals(Reason.UNAUTHORIZED, follow.advance(revoked,false).reason());
        var stalled = FollowPolicy.start(UUID.randomUUID(),actor,feet,target,2364,2964,64);
        for (int tick = 2364; tick <= 2464; tick++) {
            stalled.advance(new FollowPolicy.Facts(tick,actor,feet,actor.principal(),target,
                    true,true,true,true,false,2964,64,true),false);
        }
        assertEquals(Reason.NO_PROGRESS, stalled.state().reason());
        assertEquals(0, stalled.state().repaths());
        assertEquals(2964, stalled.state().deadline());
    }
}
