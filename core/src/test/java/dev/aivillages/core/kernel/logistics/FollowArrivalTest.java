package dev.aivillages.core.kernel.logistics;

import dev.aivillages.core.kernel.logistics.MobilityPolicy.Actor;
import dev.aivillages.core.kernel.logistics.MobilityPolicy.Point;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.logistics.FollowState.Action;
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
}
