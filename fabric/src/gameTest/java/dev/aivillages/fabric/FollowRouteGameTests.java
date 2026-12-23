package dev.aivillages.fabric;

import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import dev.aivillages.core.kernel.logistics.FollowState.Reason;
import dev.aivillages.core.kernel.logistics.MobilityPolicy.Actor;
import dev.aivillages.fabric.logistics.FollowObservationAdapter;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.level.block.Blocks;

/** Native follow sessions over a real villager and its own navigation. */
public final class FollowRouteGameTests {
    @GameTest(maxTicks=40,padding=8)
    public void aFollowStartsFromAPartialFloorTowardAFullBlockFloor(GameTestHelper h) {
        // J06 J05-ADV-15: a carrier standing on a 15/16 block (feet y+0.9375) proposed a step
        // at an interpolated height over full blocks; the safety check read it as inside the floor.
        for(int x=0;x<12;x++)for(int z=0;z<8;z++)h.setBlock(x,0,z,Blocks.STONE);
        h.setBlock(7,0,3,Blocks.DIRT_PATH);
        var level=h.getLevel();
        var villager=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,7,1,3);
        var player=h.makeMockServerPlayerInLevel();
        var started=new AtomicBoolean();
        h.runAfterDelay(5,()->{
            if(!started.compareAndSet(false,true))return;
            h.assertTrue(villager.getY()%1>.9,"carrier stands on the partial floor: y="+villager.getY());
            var floor=h.absolutePos(new net.minecraft.core.BlockPos(2,1,3));
            player.setPos(floor.getX()+.5,floor.getY(),floor.getZ()+.5);
            var actor=new Actor(UUID.randomUUID(),player.getUUID(),UUID.randomUUID(),villager.getUUID(),1,0,
                    level.dimension().identifier().toString());
            long deadline=level.getGameTime()+600;
            var route=new FollowObservationAdapter(level,villager,(requested,tick)->new FollowObservationAdapter.Control(actor,true,false,deadline,64),
                    id->id.equals(player.getUUID())?player:null).start(UUID.randomUUID(),actor,player);
            var state=route.step();
            h.assertFalse(state.terminal(),"follow stopped on its first step: "+state.reason());
            route.cancel();
            h.succeed();
        });
    }

    @GameTest(maxTicks=45, padding=8)
    public void followAcquiredDuringAJumpStartsItsFirstPathOnLanding(GameTestHelper h) {
        for (int x=0; x<12; x++) for (int z=0; z<8; z++) h.setBlock(x,0,z,Blocks.STONE);
        var level = h.getLevel();
        var carrier = h.spawnWithNoFreeWill(EntityTypes.VILLAGER,7,1,3);
        var player = h.makeMockServerPlayerInLevel();
        var floor = h.absolutePos(new net.minecraft.core.BlockPos(2,1,3));
        player.setPos(floor.getX()+.5, floor.getY(), floor.getZ()+.5);
        var actor = new Actor(UUID.randomUUID(),player.getUUID(),UUID.randomUUID(),carrier.getUUID(),1,0,
                level.dimension().identifier().toString());
        h.onEachTick(new Runnable() {
            private FollowObservationAdapter.Route route;
            private long deadline;
            @Override public void run() {
                if (h.getTick()==5) carrier.jumpFromGround();
                if (h.getTick()<10) return;
                if (route==null) {
                    h.assertTrue(!carrier.onGround() && carrier.getY() > floor.getY()+1, "handover must occur in the air");
                    deadline = level.getGameTime()+600;
                    route = new FollowObservationAdapter(level,carrier,
                            (key,tick) -> new FollowObservationAdapter.Control(actor,true,false,deadline,64),
                            id -> id.equals(player.getUUID()) ? player : null).start(UUID.randomUUID(),actor,player);
                }
                var step = route.step();
                h.assertFalse(step.terminal(), "jump mistaken for a blocked path: "+step.reason());
                h.assertTrue(step.deadline()==deadline, "follow deadline changed");
                if (!carrier.onGround()) {
                    h.assertTrue(step.repaths()==0 && carrier.getNavigation().isDone(), "no path in mid-air");
                    return;
                }
                h.assertTrue(step.traveled()>1 && step.tick()>step.acceptedTick(), "landing must cost time and travel");
                h.assertTrue(step.repaths()==1 && !carrier.getNavigation().isDone(), "navigate immediately on landing");
                route.cancel();
                h.succeed();
            }
        });
    }

    @GameTest(maxTicks=100, padding=8)
    public void followReachesThePlayerBesideAnOccupiedApproach(GameTestHelper h) {
        occupiedApproach(h,false,false);
    }

    @GameTest(maxTicks=140, padding=8)
    public void anOpenCellAcrossASolidWallDoesNotProveArrival(GameTestHelper h) {
        occupiedApproach(h,true,false);
    }

    @GameTest(maxTicks=190, padding=8)
    public void anOpenFollowCellCanHaveAnObstructedEdgeAndAClearCenter(GameTestHelper h) {
        occupiedApproach(h,false,true);
    }

    private void occupiedApproach(GameTestHelper h, boolean wall, boolean edge) {
        // The projected three-block approach lands on a partial collision shape.
        // Its neighbours on either side are reachable within the follow band.
        for (int x=0; x<12; x++) for (int z=0; z<8; z++) h.setBlock(x,0,z,Blocks.STONE);
        if (wall) {
            for (int y=1; y<=3; y++) for (int z=0; z<8; z++) h.setBlock(5,y,z,Blocks.STONE);
        } else h.setBlock(edge?3:5,1,3,Blocks.CHEST);
        var level = h.getLevel();
        var carrier = h.spawnWithNoFreeWill(EntityTypes.VILLAGER,6,1,3);
        var player = h.makeMockServerPlayerInLevel();
        var origin = h.absolutePos(new net.minecraft.core.BlockPos(0,1,0));
        if (edge) {
            // A three-block approach projects into air at (3.46, 4.03).
            // Its footprint overlaps the neighbouring chest, unlike the native node center.
            player.setPos(origin.getX()+.50,origin.getY(),origin.getZ()+4.49);
            // Keep both actors inside the eight-cell template, on the same approach line.
            carrier.setPos(origin.getX()+6.88,origin.getY(),origin.getZ()+3.50);
        } else {
            player.setPos(origin.getX()+2.5,origin.getY(),origin.getZ()+4.34);
            carrier.setPos(origin.getX()+6.87,origin.getY(),origin.getZ()+3.22);
        }
        var actor = new Actor(UUID.randomUUID(),player.getUUID(),UUID.randomUUID(),carrier.getUUID(),1,0,
                level.dimension().identifier().toString());
        h.onEachTick(new Runnable() {
            private FollowObservationAdapter.Route route;
            private long deadline;
            @Override public void run() {
                if (h.getTick()<5) return;
                if (route==null) {
                    h.assertTrue(carrier.distanceTo(player)>4 && carrier.onGround(), "start outside the follow band");
                    deadline = level.getGameTime()+600;
                    route = new FollowObservationAdapter(level,carrier,
                            (key,tick) -> new FollowObservationAdapter.Control(actor,true,false,deadline,64),
                            id -> id.equals(player.getUUID()) ? player : null).start(UUID.randomUUID(),actor,player);
                }
                var state=route.step();
                h.assertTrue(state.deadline()==deadline && route.pathLength()<=8 && route.pathNodes()<=32,
                        "movement window or native path bound changed");
                if (wall) {
                    h.assertTrue(carrier.distanceTo(player)>4, "no passage through the barrier");
                    if (!state.terminal()) return;
                    h.assertTrue(state.reason()==Reason.UNREACHABLE
                            || state.reason()==Reason.NO_PROGRESS,
                            "bounded native obstruction expected: "+state);
                    h.assertTrue(carrier.getNavigation().isDone(),"unreachable path must stop");
                    h.succeed();
                    return;
                }
                h.assertFalse(state.terminal(), "open adjacent approach rejected: "+state);
                if (carrier.distanceTo(player)>4) return;
                h.assertTrue(state.traveled()>.5 && state.traveled()<8 && state.repaths()>0,
                        "must actually walk to the arrival band");
                h.assertTrue(carrier.getNavigation().isDone(),"navigation released on arrival");
                route.cancel();
                h.succeed();
            }
        });
    }
}
