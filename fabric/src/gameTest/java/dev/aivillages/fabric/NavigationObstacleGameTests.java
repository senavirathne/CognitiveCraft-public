package dev.aivillages.fabric;

import dev.aivillages.core.kernel.logistics.MobilityObservation;
import dev.aivillages.core.kernel.logistics.MobilityPolicy;
import dev.aivillages.fabric.logistics.MinecraftNavigationAdapter;
import java.util.UUID;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.level.block.Blocks;

/** A real ground navigator and an occupied waypoint. No inventory or job completion is implied. */
public final class NavigationObstacleGameTests {
    @GameTest(maxTicks=630, padding=8)
    public void aBlockedWaypointHasAnOpenSide(GameTestHelper h) {
        occupiedWaypoint(h, Lane.OPEN);
    }

    @GameTest(maxTicks=630, padding=8)
    public void aCrowdedSingleLaneStopsEvenWhenPushesKeepMovingTheFeet(GameTestHelper h) {
        occupiedWaypoint(h, Lane.SEALED);
    }

    @GameTest(maxTicks=630, padding=8)
    public void aShorterRemainingAllowancePreventsAnUnfundedDetour(GameTestHelper h) {
        occupiedWaypoint(h, Lane.LIMITED);
    }

    private enum Lane { OPEN, SEALED, LIMITED }
    private static void occupiedWaypoint(GameTestHelper h, Lane lane) {
        for (int x=0; x<8; x++) for (int z=0; z<8; z++) h.setBlock(x,0,z,Blocks.STONE);
        h.setBlock(3,1,3,Blocks.CHEST);
        if (lane==Lane.SEALED) for (int x=0; x<8; x++) for (int y=1; y<=3; y++) {
            h.setBlock(x,y,2,Blocks.STONE);
            h.setBlock(x,y,4,Blocks.STONE);
        }
        var level=h.getLevel();
        var origin=h.absolutePos(new BlockPos(0,1,0));
        var other=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,4,1,3);
        var carrier=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,6,1,3);
        other.setPos(origin.getX()+4.24,origin.getY(),origin.getZ()+3.5);
        carrier.setPos(origin.getX()+6.85,origin.getY(),origin.getZ()+3.5);
        var identity=new MobilityPolicy.Actor(UUID.randomUUID(),UUID.randomUUID(),UUID.randomUUID(),carrier.getUUID(),
                1,1,level.dimension().identifier().toString());
        var endpoint=new MobilityPolicy.Point(identity.dimension(),origin.getX()+1.5,origin.getY(),origin.getZ()+3.5);
        h.onEachTick(new Runnable() {
            private MinecraftNavigationAdapter.Route route;
            private long deadline;
            private double previousTravel;
            private boolean encountered;
            private int starts;
            private long lastStart;
            private boolean turned;
            @Override public void run() {
                if (h.getTick()<5) return;
                if (route==null) {
                    deadline=level.getGameTime()+600;
                    route=new MinecraftNavigationAdapter(level,carrier,(key,tick) ->
                            new MinecraftNavigationAdapter.Control(identity,true,
                                    lane==Lane.LIMITED && encountered ? new MobilityPolicy.Limits(600,2.5,1.5,8,10)
                                            : MobilityPolicy.Limits.maximum(),deadline))
                            .comeCaptured(identity,endpoint);
                }
                var step=route.step(move -> {
                    h.assertTrue(starts==0 || h.getTick()-lastStart>=10, "repath cooldown");
                    starts++;
                    lastStart=h.getTick();
                    return move.getAsBoolean();
                });
                turned |= Math.abs(carrier.getZ()-endpoint.z())>.5;
                encountered |= carrier.distanceTo(other)<1;
                h.assertTrue(step.endpoint().equals(endpoint) && route.goal().deadline()==deadline,
                        "must keep the captured destination and deadline");
                h.assertTrue(step.travelBlocks()>=previousTravel && step.travelBlocks()<=64, "cumulative travel");
                previousTravel=step.travelBlocks();
                if (!step.terminal()) return;
                h.assertTrue(encountered, "must meet the other villager before arriving");
                h.assertTrue(step.elapsedTicks()<600 && carrier.getNavigation().isDone(), "finite route must stop: "+step);
                if (lane==Lane.LIMITED) {
                    h.assertTrue(!turned && starts==1 && step.repathProposals()==2
                            && step.blocker()==MobilityObservation.Blocker.TRAVEL_LIMIT,
                            "a detour cannot spend travel needed for arrival: "+step);
                    h.succeed();
                    return;
                }
                if (lane==Lane.SEALED) {
                    h.assertTrue(!turned && step.blocker()==MobilityObservation.Blocker.NO_PROGRESS
                            && step.elapsedTicks()<200, "pushes in a sealed lane must fail promptly: "+step);
                    h.succeed();
                    return;
                }
                h.assertTrue(turned && starts>=3 && step.repathProposals()==starts, "each part of the detour needs a permit");
                h.assertTrue(step.status()==MobilityObservation.Status.ARRIVED && step.feet().distance(endpoint)<=1.5,
                        "reachable route did not pass the occupied waypoint: "+step);
                h.succeed();
            }
        });
    }
}
