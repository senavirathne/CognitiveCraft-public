package dev.aivillages.fabric;

import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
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
}
