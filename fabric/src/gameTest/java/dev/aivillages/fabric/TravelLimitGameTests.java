package dev.aivillages.fabric;

import dev.aivillages.core.kernel.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Budgets.Kind.*;
import java.time.Clock;
import java.util.Map;
import java.util.UUID;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.level.block.Blocks;

/** A real path keeps moving while the dispatcher has an outstanding save. */
public final class TravelLimitGameTests {
    @GameTest(maxTicks=120, padding=8)
    public void delayedPollCannotSpendAnotherBlock(GameTestHelper h) { route(h, 3, false); }

    @GameTest(maxTicks=120, padding=8)
    public void delayedPollCanStillConfirmArrival(GameTestHelper h) { route(h, 4, false); }

    @GameTest(maxTicks=120, padding=8)
    public void entryPollCanStillConfirmArrival(GameTestHelper h) { route(h, 4, true); }

    @GameTest(maxTicks=120, padding=8)
    public void lastCrossingMayNeedTheRemainderOfTheSameStride(GameTestHelper h) { route(h, 4, true, .35); }

    private static void route(GameTestHelper h, int allowance, boolean pollOnEntry) {
        route(h,allowance,pollOnEntry,.5);
    }

    private static void route(GameTestHelper h, int allowance, boolean pollOnEntry, double offset) {
        for (int x=0; x<8; x++) {
            h.setBlock(x,0,3,Blocks.STONE);
            for (int y=1; y<=3; y++) {
                h.setBlock(x,y,2,Blocks.GLASS);
                h.setBlock(x,y,4,Blocks.GLASS);
            }
        }
        h.setBlock(7,1,3,Blocks.CHEST);
        var chest=h.absolutePos(new BlockPos(7,1,3));
        var start=h.absolutePos(new BlockPos(1,1,3));
        BootstrapGameTests.forceFixtureChunks(h,start);
        var v=h.spawnWithNoFreeWill(EntityTypes.VILLAGER,1,1,3);
        v.setPos(start.getX()+offset,start.getY(),start.getZ()+.5);
        v.setNoAi(false);
        var dimension=h.getLevel().dimension().identifier().toString();
        var actor=new ActorRef(UUID.randomUUID(),v.getUUID(),dimension);
        var run=UUID.randomUUID();
        var principal=UUID.randomUUID();
        var owner=new TrustedContext(new PrincipalRef(principal),new ScopeRef(UUID.randomUUID(),principal));
        var source=new Cuboid(dimension,start.getX(),start.getY(),start.getZ(),start.getX(),start.getY(),start.getZ());
        var box=new ContainerRef(dimension,chest.getX(),chest.getY(),chest.getZ());
        var request=new ValidatedRequest(new CapabilityRequest(CropDelivery.ID,Map.of(
                "actor",new ActorValue(actor),"amount",new IntValue(1),
                "source",new AreaValue(source),"destination",new ContainerValue(box))),
                owner,new ObservationRef(UUID.randomUUID(),0,dimension));
        var world=new FabricGatewayWorld(h.getLevel());
        var clock=Clock.systemUTC();
        var gateway=new SurvivalGateway(world,(a,e,c)->owner.equals(c),
                new SurvivalGateway.Limits(1,64,64,16,256,1,200,32),clock);
        var limits=new Budgets.Limits(Map.of(TRAVEL_BLOCKS,(long)allowance,INSTRUCTIONS,128L,ELAPSED_TICKS,200L),
                clock.millis()+15000);
        var budget=new Budgets.Ledger(limits,clock);
        var correlation=new RunCorrelation(run,new ArtifactRef(CropDelivery.ID,"c".repeat(64)),null);
        h.onEachTick(new Runnable() {
            private ActionHandle move;
            private long issued;
            private int lastX=start.getX(), crossed;
            @Override public void run() {
                if (move==null) {
                    if (!v.onGround()) return;
                    h.assertTrue(v.blockPosition().equals(start),"unexpected initial position");
                    issued=h.getTick();
                    move=gateway.start(request,correlation,GatewayPrimitives.Operation.MOVE_TO_DESTINATION.requirement(),
                            Map.of("actor",new ActorValue(actor),"destination",new ContainerValue(box)),budget);
                    var first=gateway.poll(move);
                    h.assertTrue(!first.terminal() && !v.getNavigation().isDone(),"missing live route "+first.reason());
                    return;
                }
                int x=v.blockPosition().getX();
                crossed+=Math.abs(x-lastX);
                lastX=x;
                gateway.tick();
                h.assertTrue(crossed<=allowance && v.blockPosition().getZ()==start.getZ(),
                        "unfunded crossing "+crossed+" with allowance "+allowance);
                h.assertTrue(budget.remaining(TRAVEL_BLOCKS)==allowance-crossed,
                        "native travel and charge differ at tick "+(h.getTick()-issued));
                if (!pollOnEntry && h.getTick()-issued<35) return;
                var answer=gateway.poll(move);
                if (!answer.terminal()) return;
                h.assertTrue(crossed==allowance && v.getNavigation().isDone(),"wrong stop position");
                h.assertTrue(answer.reason()==(allowance==4?null:Outcomes.Reason.BUDGET_EXHAUSTED),
                        "arrival or refusal disagrees with actual reach "+answer.reason()+" at "+v.position());
                h.assertTrue(world.recipeReach(v,chest)==(allowance==4),"native reach disagrees");
                h.assertTrue(budget.snapshot().get(ELAPSED_TICKS)==h.getTick()-issued,"lost elapsed time");
                gateway.releaseRun(run);
                h.assertTrue(!world.holds(actor,run),"retained worker");
                h.succeed();
            }
        });
    }
}
