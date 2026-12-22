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
    @GameTest(maxTicks=630, padding=18)
    public void aBlockedWaypointHasAnOpenSide(GameTestHelper h) {
        for (int x=0; x<15; x++) for (int z=0; z<9; z++) h.setBlock(x,0,z,Blocks.STONE);
        h.setBlock(7,1,3,Blocks.CHEST);
        var level=h.getLevel();
        var origin=h.absolutePos(new BlockPos(0,1,0));
        var other=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,8,1,3);
        var carrier=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,13,1,3);
        other.setPos(origin.getX()+8.24,origin.getY(),origin.getZ()+3.5);
        carrier.setPos(origin.getX()+13.85,origin.getY(),origin.getZ()+3.19);
        var identity=new MobilityPolicy.Actor(UUID.randomUUID(),UUID.randomUUID(),UUID.randomUUID(),carrier.getUUID(),
                1,1,level.dimension().identifier().toString());
        var endpoint=new MobilityPolicy.Point(identity.dimension(),origin.getX()+1.5,origin.getY(),origin.getZ()+4.5);
        h.onEachTick(new Runnable() {
            private MinecraftNavigationAdapter.Route route;
            private long deadline;
            private double previousTravel;
            private boolean encountered;
            @Override public void run() {
                if (h.getTick()<5) return;
                if (route==null) {
                    deadline=level.getGameTime()+600;
                    route=new MinecraftNavigationAdapter(level,carrier,(key,tick) ->
                            new MinecraftNavigationAdapter.Control(identity,true,MobilityPolicy.Limits.maximum(),deadline))
                            .comeCaptured(identity,endpoint);
                }
                var step=route.step();
                encountered |= carrier.distanceTo(other)<1;
                h.assertTrue(step.endpoint().equals(endpoint) && route.goal().deadline()==deadline,
                        "must keep the captured destination and deadline");
                h.assertTrue(step.travelBlocks()>=previousTravel && step.travelBlocks()<=64, "cumulative travel");
                previousTravel=step.travelBlocks();
                if (!step.terminal()) return;
                h.assertTrue(encountered, "must meet the other villager before arriving");
                h.assertTrue(step.status()==MobilityObservation.Status.ARRIVED && step.feet().distance(endpoint)<=1.5,
                        "reachable route did not pass the occupied waypoint: "+step);
                h.assertTrue(step.elapsedTicks()<600 && carrier.getNavigation().isDone(), "finite route must stop");
                h.succeed();
            }
        });
    }
}
