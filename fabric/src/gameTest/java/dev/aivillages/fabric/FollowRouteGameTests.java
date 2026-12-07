package dev.aivillages.fabric;

import java.util.UUID;
import dev.aivillages.core.kernel.logistics.MobilityPolicy.Actor;
import dev.aivillages.fabric.logistics.FollowObservationAdapter;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.level.block.Blocks;

/** Native follow sessions over a real villager and its own navigation. */
public final class FollowRouteGameTests {
    @GameTest(maxTicks=40,padding=8)
    public void aFollowStartsOverABrainPathFromBeforeItsCustody(GameTestHelper h) {
        // J06 attempts 5, 6, 13 and 14: a carrier still walking a brain path when its follow
        // took custody failed on the first step, as if another owner held its navigation.
        for(int x=0;x<12;x++)for(int z=0;z<8;z++)h.setBlock(x,0,z,Blocks.STONE);
        var level=h.getLevel();
        var villager=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,2,1,3);
        var player=h.makeMockServerPlayerInLevel();
        player.setPos(villager.getX()-2,villager.getY(),villager.getZ());
        var target=h.absolutePos(new net.minecraft.core.BlockPos(10,1,3));
        var actor=new Actor(UUID.randomUUID(),player.getUUID(),UUID.randomUUID(),villager.getUUID(),1,0,
                level.dimension().identifier().toString());
        h.runAfterDelay(5,()->{
            h.assertTrue(villager.getNavigation().moveTo(target.getX()+.5,target.getY(),target.getZ()+.5,.5),"brain path");
            long deadline=level.getGameTime()+600;
            var route=new FollowObservationAdapter(level,villager,(requested,tick)->new FollowObservationAdapter.Control(actor,true,false,deadline,64),
                    id->id.equals(player.getUUID())?player:null).start(UUID.randomUUID(),actor,player);
            h.runAfterDelay(1,()->{
                var state=route.step();
                h.assertFalse(state.terminal(),"follow stopped on its first step: "+state.reason());
                h.assertTrue(villager.getNavigation().isDone(),"brain path survived the follow's custody");
                route.cancel();
                h.succeed();
            });
        });
    }
}
