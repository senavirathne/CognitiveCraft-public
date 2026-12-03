package dev.aivillages.fabric;

import com.google.gson.Gson;
import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Contracts.ActorRef;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.LogisticsInvocation.Mode;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.fabric.storage.StorageRegistration;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.locks.LockSupport;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.Container;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.Vec3;

/** Setup and observations live only in the isolated fixture. Native effects use the production Job route. */
public final class IntegratedLogisticsGameTests {
    @GameTest(maxTicks = 3600, padding = 44, structure = "cognitivecraft_j02_tests:logistics")
    public void realJobsForCapturedComeFiniteFollowCourierAndHandoff(GameTestHelper helper) {
        helper.assertTrue("logistics-20261028".equals(System.getProperty("cognitivecraft.j02.world")),
                "Dedicated J02 GameTest world required");
        var scene = new Scene(helper);
        helper.failIfEver(() -> { if (scene.failure != null) helper.fail(scene.failure); });
        helper.succeedWhen(() -> {
            scene.step();
            helper.assertTrue(scene.phase == 13, "Awaiting J02 " + scene.phase + " " + scene.reply);
        });
    }

    private static final class Scene {
        final ServerLevel level;
        final ServerPlayer player;
        final Villager carrier, recipient;
        final BlockPos origin, source, dest;
        final Path frames;
        final Gson gson = new Gson();
        ActorRef senderRef, recipientRef;
        KernelSession kernel;
        StorageRegistration registration;
        UUID sourceId, destId, job;
        String failure, reply;
        Vec3 captured;
        int phase;
        long lastTick = -1;
        long nextStorageTick;

        Scene(GameTestHelper h) {
            level = h.getLevel();
            player = h.makeMockServerPlayerInLevel();
            player.setNoGravity(true);
            origin = h.absolutePos(new BlockPos(0, 2, 0));
            source = origin.offset(6, 0, 4);
            dest = origin.offset(18, 0, 4);
            frames = Path.of(System.getProperty("cognitivecraft.j02.frames"));
            for (int x=0; x<36; x++) for (int z=0; z<16; z++) {
                level.setBlockAndUpdate(origin.offset(x, -1, z), Blocks.STONE.defaultBlockState());
                for (int y=0; y<3; y++) level.setBlockAndUpdate(origin.offset(x, y, z), Blocks.AIR.defaultBlockState());
            }
            level.setBlock(source, Blocks.CHEST.defaultBlockState(), 2);
            level.setBlock(dest, Blocks.BARREL.defaultBlockState(), 2);
            container(source).setItem(0, new ItemStack(Items.IRON_INGOT, 10));
            container(dest).setItem(0, new ItemStack(Items.IRON_INGOT, 2));
            carrier = villager(3.5, 8.5);
            carrier.getInventory().setItem(0, new ItemStack(Items.IRON_INGOT, 3));
            recipient = villager(22.5, 8.5);
            recipient.getInventory().setItem(0, new ItemStack(Items.IRON_INGOT, 1));
        }

        Villager villager(double x, double z) {
            var actor = new Villager(EntityTypes.VILLAGER, level);
            actor.setPos(origin.getX()+x, origin.getY(), origin.getZ()+z);
            actor.removeFreeWill();
            actor.setPersistenceRequired();
            level.addFreshEntity(actor);
            return actor;
        }

        void place(double x, double z) { player.setPos(origin.getX()+x, origin.getY(), origin.getZ()+z); }

        void step() {
            long tick = level.getGameTime();
            if (lastTick == tick) return;
            lastTick = tick;
            // This GameTest server otherwise advances much faster than the
            // dedicated server while native lease and journal I/O is pending.
            if (phase >= 9) {
                LockSupport.parkNanos(Math.max(0, nextStorageTick - System.nanoTime()));
                nextStorageTick = System.nanoTime() + 50_000_000L;
            }
            try {
                switch (phase) {
                    case 0 -> {
                        kernel = AiVillages.kernel();
                        if (kernel == null) return;
                        try { registration = kernel.storageRegistration(); }
                        catch (IllegalStateException loading) { return; }
                        place(3.5, 9.5);
                        senderRef = kernel.enroll(player, carrier);
                    }
                    case 1 -> {
                        if (!kernel.enrolled(carrier) || !kernel.runtimeStorageView().ready()) return;
                        place(22.5, 9.5);
                        try { recipientRef = kernel.enroll(player, recipient); }
                        catch (IllegalStateException writing) { return; }
                        register(source, StorageRegistration.Type.CHEST, "J02 source");
                    }
                    case 2 -> {
                        if (reply == null) return;
                        sourceId = registered();
                        register(dest, StorageRegistration.Type.BARREL, "J02 destination");
                    }
                    case 3 -> {
                        if (reply == null) return;
                        destId = registered();
                        grant(sourceId, Permission.WITHDRAW);
                    }
                    case 4 -> {
                        if (!updated("GRANT")) return;
                        grant(destId, Permission.DEPOSIT);
                    }
                    case 5 -> {
                        if (!updated("GRANT")) return;
                        place(11.5, 8.5);
                        captured = player.position();
                        if (!submit(Mode.COME, 600, null, null, null, 1)) return;
                        frame("come-start", null);
                        place(22.5, 13.5);
                    }
                    case 6 -> {
                        var row = completed();
                        if (row == null) return;
                        check(carrier.position().distanceTo(captured) <= 1.6 && carrier.distanceTo(player) > 4,
                                "COME must reach the captured native position");
                        frame("come-end", row);
                        place(18.5, 8.5);
                    }
                    case 7 -> {
                        if (!submit(Mode.FOLLOW, 160, null, null, null, 1)) return;
                        frame("follow-start", null);
                    }
                    case 8 -> {
                        var row = completed();
                        if (row == null) return;
                        check(carrier.distanceTo(player) <= 4.5 && row.current().effects() > 0, "Finite follow did not move natively");
                        check(row.usage().getOrDefault(Budgets.Kind.ELAPSED_TICKS, 0L) == 161,
                                "Follow must complete at its original finite deadline");
                        frame("follow-end", row);
                    }
                    case 9 -> {
                        if (!submit(Mode.TRANSFER_EXISTING, 1200, sourceId, destId, null, 4)) return;
                        frame("courier-start", null);
                    }
                    case 10 -> {
                        var row = completed();
                        if (row == null) return;
                        check(vector().equals(List.of(6,3,6,1)), "Courier must conserve exact native stock");
                        frame("courier-end", row);
                    }
                    case 11 -> {
                        if (!submit(Mode.HANDOFF, 600, null, null, recipientRef.citizenId(), 2)) return;
                        frame("handoff-start", null);
                    }
                    case 12 -> {
                        var row = completed();
                        if (row == null) return;
                        check(vector().equals(List.of(6,1,6,3)), "Handoff must transfer only the original native sender units");
                        frame("handoff-end", row);
                    }
                    default -> { return; }
                }
                phase++;
            } catch (RuntimeException fault) {
                failure = "J02 phase " + phase + " " + fault;
                fault.printStackTrace();
            }
        }

        boolean submit(Mode mode, int ticks, UUID from, UUID to, UUID target, int quantity) {
            if (!kernel.runtimeStorageView().ready()) return false;
            var result = kernel.submitLogistics(player, UUID.randomUUID(), mode, senderRef.citizenId(), ticks, from, to,
                    target, mode.movesOnly() ? null : "minecraft:iron_ingot", quantity);
            check(result.accepted(), "Admission " + result);
            job = result.job().id();
            return true;
        }

        Jobs.Job completed() {
            Jobs.Job row;
            try { row = kernel.queuedJob(player, job); }
            catch (SecurityException writing) { return null; }
            if (row.state() == Jobs.State.INTERRUPTED)
                throw new IllegalStateException(kernel.logisticsStatus(player, job));
            if (!row.state().terminal()) return null;
            check(row.state() == Jobs.State.SUCCEEDED && row.fulfilled() == 0, "A Job ended " + kernel.logisticsStatus(player, job));
            return row;
        }

        void grant(UUID storage, Permission permission) {
            reply = null;
            registration.share(player, storage, new Owner(OwnerKind.PLAYER, player.getUUID()), permission, false, result -> reply = result);
        }

        boolean updated(String kind) {
            if (reply == null) return false;
            check(reply.startsWith("Storage " + kind + "="), reply);
            return true;
        }

        UUID registered() {
            check(reply.startsWith("Storage registered="), reply);
            return UUID.fromString(reply.split("[= ]")[2]);
        }

        void register(BlockPos pos, StorageRegistration.Type type, String name) {
            player.setPos(pos.getX()+.5, pos.getY(), pos.getZ()+3.1);
            var delta = Vec3.atCenterOf(pos).subtract(player.getEyePosition());
            float yaw = (float)Math.toDegrees(Math.atan2(-delta.x, delta.z));
            player.setYRot(yaw);
            player.setYHeadRot(yaw);
            player.setXRot((float)-Math.toDegrees(Math.atan2(delta.y, Math.hypot(delta.x, delta.z))));
            var offer = registration.propose(player, type, name, null, Role.MATERIALS, false);
            UUID token = UUID.fromString(offer.substring(offer.indexOf("selection=")+10).split(" ")[0]);
            reply = null;
            check(registration.confirm(player, token, text -> reply = text).equals("Storage registration pending"), "Registration confirmation");
        }

        Container container(BlockPos p) { return (Container)level.getBlockEntity(p); }
        int count(Container target) {
            int total = 0;
            for (int i=0; i<target.getContainerSize(); i++) {
                var stack = target.getItem(i);
                if (stack.is(Items.IRON_INGOT)) total += stack.getCount();
            }
            return total;
        }
        List<Integer> vector() { return List.of(count(container(source)), count(carrier.getInventory()),
                count(container(dest)), count(recipient.getInventory())); }
        List<Double> point(Vec3 pos) { return List.of(pos.x, pos.y, pos.z); }

        void frame(String kind, Jobs.Job row) {
            Map<String,Object> data = new LinkedHashMap<>();
            data.put("case", "J02-GT01");
            data.put("event", kind);
            data.put("tick", level.getGameTime());
            data.put("seed", level.getSeed());
            data.put("principal", player.getUUID());
            data.put("carrier", carrier.getUUID());
            data.put("recipient", recipient.getUUID());
            data.put("root", job);
            data.put("native_vector", vector());
            data.put("actor_position", point(carrier.position()));
            data.put("player_position", point(player.position()));
            data.put("captured", point(captured));
            if (row != null) {
                data.put("owner", row.origin().principal().id());
                data.put("attempt", row.current().id());
                data.put("generation", row.generation());
                data.put("effects", row.current().effects());
                data.put("allowance", row.allowance().maxima());
                data.put("usage", row.current().usage());
                data.put("credited", row.fulfilled());
                data.put("evidence", row.current().terminal().completion());
                data.put("status", kernel.logisticsStatus(player, job));
            }
            try { Files.writeString(frames, gson.toJson(data)+"\n", StandardOpenOption.CREATE, StandardOpenOption.APPEND); }
            catch (IOException failed) { throw new IllegalStateException(failed); }
        }

        void check(boolean condition, String message) { if (!condition) throw new IllegalStateException(message); }
    }
}
