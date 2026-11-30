package dev.aivillages.fabric.storage;

import dev.aivillages.core.kernel.storage.StorageBindingRules;
import dev.aivillages.core.kernel.storage.StorageCapabilities.Refusal;
import dev.aivillages.core.kernel.storage.contract.StorageCodec;
import dev.aivillages.core.kernel.storage.contract.StorageWire;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.BlockGetter;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.minecraft.world.level.block.entity.RandomizableContainerBlockEntity;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.HitResult;

/** A loaded, protected server ray hit and the exact native members observed in that tick. */
record StorageSelection(ServerLevel level, BlockPos selected, List<Member> members, long distanceMilliblocks,
                        UUID liveInstanceToken) {
    record Member(BlockEntity entity, BlockState topology, long lifecycle, StorageMarkerAccess.Marker marker) {
        Member(BlockEntity entity) {
            this(entity, entity.getBlockState(), ((StorageMarkerAccess) entity).cognitivecraft$lifecycle(),
                    ((StorageMarkerAccess) entity).cognitivecraft$marker());
        }

        boolean matches(Member current) {
            return entity == current.entity && lifecycle == current.lifecycle
                    && java.util.Objects.equals(marker, current.marker)
                    && !StorageIncarnationAdapter.topologyChanged(topology, current.topology);
        }
    }

    static StorageSelection capture(ServerPlayer player, StorageIncarnationAdapter nativeStorage) {
        ServerLevel level = player.level();
        double reach = Math.min(6, player.blockInteractionRange());
        if (!Double.isFinite(reach) || reach <= 0 || player.isSpectator())
            throw new SecurityException("Storage selection unavailable");
        var eye = player.getEyePosition();
        var end = eye.add(player.getViewVector(1.0F).scale(reach));
        boolean loaded = BlockGetter.traverseBlocks(eye, end, level,
                (world, pos) -> world.getChunkSource().getChunkNow(pos.getX() >> 4, pos.getZ() >> 4) == null ? Boolean.FALSE : null,
                world -> true);
        if (!loaded) throw new IllegalStateException("Storage selection crosses an unloaded chunk");
        var hit = level.clip(new ClipContext(eye, end, ClipContext.Block.OUTLINE, ClipContext.Fluid.NONE, player));
        double distance = eye.distanceTo(hit.getLocation());
        if (hit.getType() != HitResult.Type.BLOCK || distance > reach)
            throw new IllegalArgumentException("Look directly at a chest or barrel within interaction reach");
        var members = nativeStorage.members(hit.getBlockPos());
        if (members.stream().anyMatch(member -> !permits(player, level, member.getBlockPos())))
            throw new SecurityException("Storage selection unavailable");
        return new StorageSelection(level, hit.getBlockPos().immutable(), members.stream().map(Member::new).toList(),
                Math.round(distance * 1000), UUID.randomUUID());
    }

    static boolean permits(ServerPlayer player, ServerLevel level, BlockPos pos) {
        if (player.level() != level || !player.isAlive() || player.isRemoved()
                || player.hasDisconnected() || player.isSpectator()
                || !level.getWorldBorder().isWithinBounds(pos) || !level.mayInteract(player, pos)
                || level.getChunkSource().getChunkNow(pos.getX() >> 4, pos.getZ() >> 4) == null) return false;
        if (!(level.getBlockEntity(pos) instanceof RandomizableContainerBlockEntity container)
                || container.isLocked() || container.getLootTable() != null) return false;
        // Use D's exact vanilla eligibility without opening a menu or reading any inventory slot.
        return (container.getBlockState().is(Blocks.CHEST)
                ? ChestStorageAdapter.refusal(level, pos) : BarrelStorageAdapter.refusal(level, pos)) == Refusal.NONE;
    }

    String adapter() {
        if (members.size() == 2) return StorageBindingRules.DOUBLE;
        return members.getFirst().topology().is(Blocks.BARREL) ? StorageBindingRules.BARREL : StorageBindingRules.SINGLE;
    }

    List<BlockEntity> entities() { return members.stream().map(Member::entity).toList(); }

    boolean matches(StorageSelection current) {
        if (level != current.level || !selected.equals(current.selected) || members.size() != current.members.size())
            return false;
        for (int i = 0; i < members.size(); i++) if (!members.get(i).matches(current.members.get(i))) return false;
        return true;
    }

    StorageWire.Message witness(StorageRegistrationConfirmation.Offer<StorageSelection> offer, UUID epoch) {
        var scope = offer.scope();
        var entity = members.stream().map(Member::entity).filter(be -> be.getBlockPos().equals(selected)).findFirst().orElseThrow();
        var member = Map.of("block_registry_id", BuiltInRegistries.BLOCK.getKey(entity.getBlockState().getBlock()).toString(),
                "live_instance_token", liveInstanceToken.toString(), "x", selected.getX(), "y", selected.getY(), "z", selected.getZ());
        var trustedScope = Map.of("world_id", scope.scope().worldId().toString(),
                "domain_id", scope.scope().domainId().toString(), "principal_id", scope.principal().id().toString());
        return StorageCodec.selectionWitness(Map.of("selection_id", offer.id().toString(), "scope", trustedScope,
                "dimension", level.dimension().identifier().toString(), "lifecycle_epoch", epoch.toString(),
                "selection_revision", offer.revision(), "member", member, "captured_tick", offer.captured(),
                "expires_tick", offer.expires(), "distance_milliblocks", distanceMilliblocks, "line_of_sight", true));
    }
}
