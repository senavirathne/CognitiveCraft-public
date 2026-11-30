package dev.aivillages.fabric;

import com.google.gson.Gson;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.fabric.storage.StorageMarkerAccess;
import dev.aivillages.fabric.storage.StorageRegistration;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import net.fabricmc.fabric.api.gametest.v1.GameTest;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.util.ProblemReporter;
import net.minecraft.world.Container;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.minecraft.world.level.block.entity.RandomizableContainerBlockEntity;
import net.minecraft.world.level.block.state.properties.ChestType;
import net.minecraft.world.level.storage.TagValueInput;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;

/** Test-only setup. Registration, authority, retention and marker writes use the real A composition. */
public final class IntegratedStorageRegistrationGameTests {
    private static final String KEY = "cognitivecraft_storage_v1";

    @GameTest(maxTicks = 3000, padding = 24)
    public void nativeSelectionAndRetainedRegistration(GameTestHelper helper) {
        helper.assertTrue("registration-20261028".equals(System.getProperty("cognitivecraft.j01.world")),
                "The dedicated J01 world is required");
        var driver = new Driver(helper);
        helper.failIfEver(() -> { if (driver.failure != null) helper.fail(driver.failure); });
        helper.succeedWhen(() -> {
            driver.step();
            helper.assertTrue(driver.phase == 9, "Awaiting real registration phase " + driver.phase);
        });
    }

    private static final class Driver {
        final GameTestHelper h;
        final ServerPlayer a, b;
        final BlockPos single, barrel, pair, companion, uncertain;
        final Path frames;
        StorageRegistration owner;
        UUID token, singleId, barrelId, pairId;
        String reply, failure;
        StorageMarkerAccess.Marker original;
        long expires;
        int phase;

        Driver(GameTestHelper h) {
            this.h = h;
            frames = Path.of(System.getProperty("cognitivecraft.j01.frames"));
            a = h.makeMockServerPlayerInLevel();
            b = h.makeMockServerPlayerInLevel();
            a.setUUID(UUID.randomUUID());
            b.setUUID(UUID.randomUUID());
            a.setNoGravity(true);
            b.setNoGravity(true);
            single = h.absolutePos(new BlockPos(2, 2, 2));
            barrel = h.absolutePos(new BlockPos(7, 2, 2));
            pair = h.absolutePos(new BlockPos(12, 2, 2));
            companion = pair.east();
            uncertain = h.absolutePos(new BlockPos(17, 2, 2));
            var level = h.getLevel();
            var chest = Blocks.CHEST.defaultBlockState().setValue(ChestBlock.FACING, Direction.NORTH);
            level.setBlock(single, chest, 2);
            level.setBlock(barrel, Blocks.BARREL.defaultBlockState(), 2);
            level.setBlock(companion, chest.setValue(ChestBlock.TYPE, ChestType.RIGHT), 2);
            level.setBlock(pair, chest.setValue(ChestBlock.TYPE, ChestType.LEFT), 2);
            level.setBlock(uncertain, Blocks.BARREL.defaultBlockState(), 2);
            ((Container) block(single)).setItem(0, new ItemStack(Items.IRON_INGOT, 3));
            ((Container) block(barrel)).setItem(0, new ItemStack(Items.GOLD_INGOT, 4));
        }

        void step() {
            try {
                switch (phase) {
                    case 0 -> start();
                    case 1 -> refresh();
                    case 2 -> {
                        if (reply == null) return;
                        singleId = registered();
                        original = marker(single);
                        frame("single", Map.of("id", singleId, "reply", reply, "native", facts(single)));
                        register(barrel, StorageRegistration.Type.BARREL, "Barrel");
                        phase++;
                    }
                    case 3 -> {
                        if (reply == null) return;
                        barrelId = registered();
                        frame("barrel", Map.of("id", barrelId, "reply", reply, "native", facts(barrel)));
                        register(pair, StorageRegistration.Type.CHEST, "Double chest");
                        phase++;
                    }
                    case 4 -> {
                        if (reply == null) return;
                        pairId = registered();
                        var left = marker(pair);
                        var right = marker(companion);
                        check(left != null && right != null && !left.incarnation().equals(right.incarnation()),
                                "Both double members must have distinct native markers");
                        frame("double", Map.of("id", pairId, "reply", reply, "left", facts(pair), "right", facts(companion)));
                        reply = null;
                        owner.rename(a, singleId, "Renamed", message -> reply = message);
                        phase++;
                    }
                    case 5 -> {
                        if (reply == null) return;
                        check(reply.startsWith("Storage RENAME="), reply);
                        var inspected = owner.inspect(a, singleId);
                        check(original.equals(marker(single)) && inspected.contains("label=[Renamed]")
                                && inspected.contains("revision=3 generation=1 acl_revision=0"), "Rename changed native identity");
                        frame("rename", Map.of("reply", reply, "inspected", inspected, "native", facts(single)));
                        reply = null;
                        owner.share(a, pairId, new Owner(OwnerKind.PLAYER, b.getUUID()), Permission.INSPECT, false,
                                message -> reply = message);
                        phase++;
                    }
                    case 6 -> {
                        if (reply == null) return;
                        check(reply.startsWith("Storage GRANT="), reply);
                        String allowed = owner.inspect(b, pairId);
                        check(allowed.contains("state=VERIFIED_LIVE"), "Explicit inspect grant did not resolve double");
                        var old = block(companion);
                        var state = old.getBlockState();
                        h.getLevel().destroyBlock(companion, false);
                        h.getLevel().setBlock(companion, state, 2);
                        check(block(companion) != old && marker(companion) == null, "Replacement retained member marker");
                        String stale = owner.inspect(b, pairId);
                        String admin = owner.inspect(a, pairId);
                        check(stale.equals("Storage unavailable") && admin.contains("state=UNVERIFIED"),
                                "Replacement inherited old ACL or live authority");
                        frame("replacement", Map.of("allowed", allowed, "foreign", stale, "owner", admin,
                                "same_entity", false, "native", facts(companion)));
                        phase++;
                    }
                    case 7 -> unknownMarker();
                    case 8 -> {
                        check(facts(single).get("count").equals(3) && facts(barrel).get("count").equals(4), "Registration changed inventory");
                        frame("inventory", Map.of("single", facts(single), "barrel", facts(barrel)));
                        phase++;
                    }
                    default -> { }
                }
            } catch (RuntimeException failed) {
                failure = failed.toString();
            }
        }

        private void start() {
            var session = AiVillages.kernel();
            if (session == null) return;
            try { owner = session.storageRegistration(); }
            catch (IllegalStateException loading) { return; }
            aim(single, 8.0);
            boolean distant = false;
            try { owner.propose(a, StorageRegistration.Type.CHEST, "Distant", null, Role.MATERIALS, false); }
            catch (IllegalArgumentException | IllegalStateException expected) { distant = true; }
            check(distant && marker(single) == null, "Distant selection was accepted");
            var right = (RandomizableContainerBlockEntity) block(companion);
            var loot = ResourceKey.create(Registries.LOOT_TABLE, Identifier.parse("minecraft:chests/simple_dungeon"));
            right.setLootTable(loot);
            aim(pair, 2.6);
            boolean companionRefused = false;
            try { owner.propose(a, StorageRegistration.Type.CHEST, "Protected pair", null, Role.MATERIALS, false); }
            catch (SecurityException expected) { companionRefused = true; }
            check(companionRefused && loot.equals(right.getLootTable()) && marker(pair) == null && marker(companion) == null,
                    "The unselected member's native restriction was bypassed");
            String retainedLoot = right.getLootTable().identifier().toString();
            right.setLootTable(null);
            aim(single, 2.6);
            String summary = owner.propose(a, StorageRegistration.Type.CHEST, "Single", null, Role.MATERIALS, false);
            token = selected(summary);
            expires = h.getLevel().getGameTime() + 40;
            boolean foreign = false;
            try { owner.confirm(b, token, message -> reply = message); }
            catch (SecurityException expected) { foreign = true; }
            check(foreign && marker(single) == null && reply == null, "Foreign confirmation changed storage");
            frame("preview", Map.of("summary", summary, "tick", h.getLevel().getGameTime(),
                    "a", a.getUUID(), "b", b.getUUID(), "native", facts(single),
                    "distant_refused", distant, "companion_refused", companionRefused, "companion_loot_retained", retainedLoot));
            phase++;
        }

        private void refresh() {
            if (h.getLevel().getGameTime() < expires) return;
            String refreshed = owner.confirm(a, token, message -> reply = message);
            UUID fresh = selected(refreshed);
            check(!fresh.equals(token) && reply == null && marker(single) == null, "Expired confirmation wrote a marker");
            frame("refresh", Map.of("summary", refreshed, "tick", h.getLevel().getGameTime(), "native", facts(single)));
            check(owner.confirm(a, fresh, message -> reply = message).equals("Storage registration pending"), "Fresh confirmation not accepted");
            phase++;
        }

        private void unknownMarker() {
            var be = block(uncertain);
            var tag = be.saveWithFullMetadata(h.getLevel().registryAccess());
            var opaque = new CompoundTag();
            opaque.putInt("version", 777);
            opaque.putString("opaque", "retained native data");
            tag.put(KEY, opaque);
            be.loadWithComponents(TagValueInput.create(ProblemReporter.DISCARDING, h.getLevel().registryAccess(), tag));
            aim(uncertain, 2.6);
            boolean refused = false;
            try { owner.propose(a, StorageRegistration.Type.BARREL, "Unknown", null, Role.MATERIALS, false); }
            catch (IllegalStateException expected) { refused = true; }
            var saved = be.saveWithFullMetadata(h.getLevel().registryAccess());
            check(refused && marker(uncertain) == null && ((StorageMarkerAccess) be).cognitivecraft$malformedMarker(),
                    "Unknown marker registered or decoded");
            check(tag.equals(saved), "Unknown native marker round trip lost bytes");
            frame("unknown-marker", Map.of("before", tag.toString(), "after", saved.toString(), "refused", refused));
            phase++;
        }

        private void register(BlockPos pos, StorageRegistration.Type type, String label) {
            aim(pos, 2.6);
            var summary = owner.propose(a, type, label, null, Role.OUTPUT, false);
            reply = null;
            owner.confirm(a, selected(summary), message -> reply = message);
        }

        private UUID registered() {
            check(reply.startsWith("Storage registered=") && reply.contains("state=VERIFIED_LIVE"), reply);
            return UUID.fromString(reply.split("[= ]")[2]);
        }

        private static UUID selected(String summary) {
            return UUID.fromString(summary.substring(summary.indexOf("selection=") + 10).split(" ")[0]);
        }

        private void aim(BlockPos at, double distance) {
            a.setPos(at.getX() + 0.5, at.getY(), at.getZ() + 0.5 + distance);
            Vec3 delta = Vec3.atCenterOf(at).subtract(a.getEyePosition());
            float yaw = (float) Math.toDegrees(Math.atan2(-delta.x, delta.z));
            a.setYRot(yaw);
            a.setYHeadRot(yaw);
            a.setXRot((float) -Math.toDegrees(Math.atan2(delta.y, Math.hypot(delta.x, delta.z))));
            if (distance < 3) {
                var hit = a.pick(Math.min(a.blockInteractionRange(), 6), 1, false);
                check(hit instanceof BlockHitResult blockHit && blockHit.getType() == HitResult.Type.BLOCK
                                && blockHit.getBlockPos().equals(at),
                        "Fixture ray misses " + at + " eye=" + a.getEyePosition() + " view=" + a.getViewVector(1)
                                + " hit=" + hit.getLocation() + " reach=" + a.blockInteractionRange());
            }
        }

        private BlockEntity block(BlockPos at) { return h.getLevel().getBlockEntity(at); }
        private StorageMarkerAccess.Marker marker(BlockPos at) { return ((StorageMarkerAccess) block(at)).cognitivecraft$marker(); }
        private Map<String, Object> facts(BlockPos at) {
            var be = block(at);
            var marker = marker(at);
            return Map.of("at", List.of(at.getX(), at.getY(), at.getZ()), "state", be.getBlockState().toString(),
                    "tag", be.saveWithFullMetadata(h.getLevel().registryAccess()).toString(),
                    "marker", marker == null ? "" : marker.incarnation().toString(), "count", ((Container) be).getItem(0).getCount());
        }
        private void frame(String step, Map<String, ?> data) {
            try {
                Files.writeString(frames, new Gson().toJson(Map.of("step", step, "data", data)) + "\n",
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            } catch (IOException error) {
                throw new IllegalStateException("Could not retain native observation", error);
            }
        }
        private static void check(boolean ok, String message) {
            if (!ok) throw new IllegalStateException(message);
        }
    }
}
