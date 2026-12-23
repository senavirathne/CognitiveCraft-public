package dev.aivillages.fabric;

import dev.aivillages.fabric.runtime.evidence.LiveHarvestDrop;
import java.util.function.BooleanSupplier;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.phys.Vec3;

/** Reserve only a stack just created by the caller's own native harvest. */
final class CropDrops {
    private CropDrops() { }

    static void reserve(ItemEntity entity, Villager worker, BooleanSupplier live) {
        // Set the crop down at its source, within the stationary worker's checked reach.
        entity.setDeltaMovement(new Vec3(0,entity.getDeltaMovement().y,0));
        entity.setThrower(worker);
        entity.setTarget(entity.getUUID());
        ((LiveHarvestDrop)entity).cognitivecraft$liveCustody(worker.getUUID(),
                () -> worker.isAlive() && !worker.isRemoved() && live.getAsBoolean());
    }
}
