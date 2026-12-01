package dev.aivillages.fabric;

import com.google.gson.Gson;
import dev.aivillages.core.kernel.Contracts.ActorRef;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.fabric.storage.StorageRegistration;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.Container;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.Vec3;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

/** The isolated native world owns setup and observation only. A owns each execution and receipt. */
public final class SameRootAssistanceGameTests {
    @GameTest(maxTicks=4200,padding=44,structure="cognitivecraft_j03_tests:assistance")
    public void missingMaterialsContinueOnlyTheOriginalRoot(GameTestHelper helper) {
        helper.assertTrue("assistance-20261028".equals(System.getProperty("cognitivecraft.j03.world")),"Isolated native world required");
        var test=new Scene(helper);
        helper.failIfEver(() -> { if(test.failure!=null)helper.fail(test.failure); });
        helper.succeedWhen(() -> {
            test.step();
            helper.assertTrue(test.phase==10,"Awaiting J03 phase "+test.phase+" "+test.feedback);
        });
    }

    private static final class Scene {
        final Gson gson=new Gson();
        final ServerLevel level;
        final ServerPlayer player;
        final Villager worker;
        final BlockPos source, wrong, destination;
        final Path trace=Path.of(System.getProperty("cognitivecraft.j03.frames"));
        KernelSession kernel;
        StorageRegistration registration;
        ActorRef actor;
        UUID storage, root, question;
        long revision,lastTick=-1;
        long nextTickNanos;
        int phase;
        Item material;
        String feedback,failure;

        Scene(GameTestHelper helper) {
            level=helper.getLevel();
            player=helper.makeMockServerPlayerInLevel();
            player.setNoGravity(true);
            var origin=helper.absolutePos(new BlockPos(0,2,0));
            source=origin.offset(6,0,5);
            wrong=origin.offset(6,0,11);
            destination=origin.offset(13,0,5);
            for(int x=0;x<36;x++)for(int z=0;z<16;z++) {
                level.setBlockAndUpdate(origin.offset(x,-1,z),Blocks.STONE.defaultBlockState());
                for(int y=0;y<3;y++)level.setBlockAndUpdate(origin.offset(x,y,z),Blocks.AIR.defaultBlockState());
            }
            level.setBlock(source,Blocks.CHEST.defaultBlockState(),2);
            level.setBlock(wrong,Blocks.BARREL.defaultBlockState(),2);
            level.setBlock(destination,Blocks.BARREL.defaultBlockState(),2);
            worker=new Villager(EntityTypes.VILLAGER,level);
            worker.setPos(origin.getX()+4.5,origin.getY(),origin.getZ()+7.5);
            worker.removeFreeWill();
            worker.setPersistenceRequired();
            level.addFreshEntity(worker);
        }

        void step() {
            if(lastTick==level.getGameTime())return;
            lastTick=level.getGameTime();
            try {
                switch(phase) {
                    case 0 -> {
                        kernel=AiVillages.kernel();
                        if(kernel==null)return;
                        try { registration=kernel.storageRegistration(); }
                        catch(IllegalStateException loading) { return; }
                        lookAtSource();
                        actor=kernel.enroll(player,worker);
                    }
                    case 1 -> {
                        if(!kernel.enrolled(worker)||!kernel.runtimeStorageView().ready())return;
                        lookAtSource();
                        var offer=registration.propose(player,StorageRegistration.Type.CHEST,"J03 materials",null,Role.MATERIALS,false);
                        var token=UUID.fromString(offer.substring(offer.indexOf("selection=")+10).split(" ")[0]);
                        require("Storage registration pending".equals(registration.confirm(player,token,text -> feedback=text)),"Original registration");
                    }
                    case 2 -> {
                        if(feedback==null)return;
                        require(feedback.startsWith("Storage registered="),feedback);
                        storage=UUID.fromString(feedback.split("[= ]")[2]);
                        grant(Permission.WITHDRAW);
                    }
                    case 3 -> {
                        if(feedback==null)return;
                        require(feedback.startsWith("Storage GRANT="),feedback);
                        grant(Permission.DEPOSIT);
                    }
                    case 4 -> {
                        if(feedback==null||!kernel.runtimeStorageView().ready())return;
                        require(feedback.startsWith("Storage GRANT="),feedback);
                        var request=kernel.queueProduction(player,actor.citizenId(),"sticks",4,
                                new int[]{source.getX(),source.getY(),source.getZ(),destination.getX(),destination.getY(),destination.getZ()});
                        require(request.accepted(),"Original goal refused "+request);
                        root=request.id();
                    }
                    case 5 -> {
                        var row=job();
                        if(row==null||!row.waitingForAssistance())return;
                        var wait=row.assistance();
                        question=wait.dialogue().questionId();
                        revision=wait.dialogue().dialogueRevision();
                        require(wait.source().storage().equals(storage)&&wait.minimumStock()==2&&wait.item().registryId().endsWith("_planks")
                                &&row.attempts().isEmpty()&&row.fulfilled()==0,"Expected exact two plank shortage with zero results");
                        material=BuiltInRegistries.ITEM.getValue(Identifier.parse(wait.item().registryId()));
                        frame("wait-missing-two",row);
                        box(source).setItem(0,new ItemStack(Items.IRON_INGOT,2));
                        box(wrong).setItem(0,new ItemStack(material,2));
                    }
                    case 6 -> {
                        if(!kernel.runtimeStorageView().ready())return;
                        checkReply(revision);
                    }
                    case 7 -> {
                        var row=job();
                        if(row==null||row.assistance().dialogue().dialogueRevision()==revision||!kernel.runtimeStorageView().ready())return;
                        require(row.waitingForAssistance()&&row.attempts().isEmpty()&&row.fulfilled()==0,"False claim advanced the Job");
                        frame("false-claim",row);
                        require(kernel.assistanceReply(player,root,question,revision).contains("refused"),"Consumed reply accepted");
                    }
                    case 8 -> {
                        var row=job();

                        if(row==null)return;
                        awaitReplyWindow(row.assistance().dialogue().nextCheckMillis());
                        box(source).setItem(1,new ItemStack(material,2));
                        frame("exact-supply",row);
                        checkReply(row.assistance().dialogue().dialogueRevision());
                    }
                    case 9 -> {
                        paceProductionTick();
                        var row=job();
                        if(row==null)return;
                        require(row.state()!=Jobs.State.INTERRUPTED,"The original attempt stopped "+row);
                        if(!row.state().terminal())return;
                        require(row.state()==Jobs.State.SUCCEEDED&&row.fulfilled()==4&&row.attempts().size()==1,"Failed original continuation "+row);
                        require(count(box(source),material)==0&&count(box(wrong),material)==2&&count(box(destination),Items.STICK)==4,
                                "Actual inventory differs");
                        frame("original-completed",row);
                    }
                    default -> { return; }
                }
                phase++;
            } catch (RuntimeException error) {
                failure="J03 phase "+phase+" "+error;
                error.printStackTrace();
            }
        }

        // Give the native Job and effect writers the same tick interval as the
        // ordinary dedicated server during the measured continuation.
        void paceProductionTick() {
            long remaining=nextTickNanos-System.nanoTime();
            if(remaining>0) {
                try { TimeUnit.NANOSECONDS.sleep(remaining); }
                catch(InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException("Interrupted native tick pacing",interrupted);
                }
            }
            nextTickNanos=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(50);
        }

        // The GameTest server advances native ticks as fast as possible. Synchronize
        // this fixture with the real C backoff before its next native input.
        void awaitReplyWindow(long eligibleAt) {
            long millis=eligibleAt-System.currentTimeMillis();
            require(millis<=2_000,"Unexpected first reply backoff");
            if(millis<=0)return;
            try { Thread.sleep(millis); }
            catch(InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException("Interrupted native test pacing",interrupted);
            }
        }

        void checkReply(long sequence) {
            String message=kernel.assistanceReply(player,root,question,sequence);
            require("Assistance inventory check pending".equals(message),message);
        }
        void grant(Permission permission) {
            feedback=null;
            registration.share(player,storage,new Owner(OwnerKind.PLAYER,player.getUUID()),permission,false,text -> feedback=text);
        }
        void lookAtSource() {
            player.setPos(source.getX()+.5,source.getY(),source.getZ()+3.1);
            var delta=Vec3.atCenterOf(source).subtract(player.getEyePosition());
            float yaw=(float)Math.toDegrees(Math.atan2(-delta.x,delta.z));
            player.setYRot(yaw);
            player.setYHeadRot(yaw);
            player.setXRot((float)-Math.toDegrees(Math.atan2(delta.y,Math.hypot(delta.x,delta.z))));
        }
        Jobs.Job job() {
            try { return kernel.queuedJob(player,root); }
            catch (SecurityException pending) { return null; }
        }
        Container box(BlockPos point) { return (Container)level.getBlockEntity(point); }
        int count(Container container,Item item) {
            int n=0;
            for(int slot=0;slot<container.getContainerSize();slot++)
                if(container.getItem(slot).is(item))n+=container.getItem(slot).getCount();
            return n;
        }
        void frame(String event,Jobs.Job row) {
            var wait=row.assistance();
            Map<String,Object> frame=new LinkedHashMap<>();
            frame.put("case","J03-GT01");
            frame.put("event",event);
            frame.put("seed",level.getSeed());
            frame.put("tick",level.getGameTime());
            frame.put("observed_ms",System.currentTimeMillis());
            frame.put("recheck_due_ms",wait.dialogue().nextCheckMillis());
            frame.put("root",row.id());
            frame.put("owner",row.origin().principal().id());
            frame.put("citizen",actor.citizenId());
            frame.put("entity",actor.entityId());
            frame.put("question",wait.dialogue().questionId());
            frame.put("revision",wait.dialogue().dialogueRevision());
            frame.put("generation",row.generation());
            frame.put("storage",wait.source().storage());
            frame.put("item",wait.item().registryId());
            frame.put("waiting",row.waitingForAssistance());
            frame.put("attempts",row.attempts().stream().map(Jobs.Attempt::id).toList());
            frame.put("remaining",4-row.fulfilled());
            frame.put("credit",row.fulfilled());
            frame.put("deadline",row.allowance().deadlineEpochMillis());
            frame.put("budget",row.allowance().maxima());
            frame.put("usage",row.usage());
            frame.put("effects",row.effects());
            frame.put("stock",List.of(count(box(source),material),count(box(wrong),material),
                    count(box(destination),Items.STICK),count(box(source),Items.IRON_INGOT)));
            try { Files.writeString(trace,gson.toJson(frame)+"\n",StandardOpenOption.CREATE,StandardOpenOption.APPEND); }
            catch(IOException failed) { throw new IllegalStateException(failed); }
        }
        static void require(boolean valid,String description) {
            if(!valid)throw new IllegalStateException(description);
        }
    }
}
