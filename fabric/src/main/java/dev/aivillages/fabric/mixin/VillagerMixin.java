package dev.aivillages.fabric.mixin;
import dev.aivillages.fabric.AiVillages;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.entity.npc.villager.Villager;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Unique;
import org.spongepowered.asm.mixin.injection.*;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Lease only the brain; navigation, movement and health still tick normally. */
@Mixin(Villager.class)
public abstract class VillagerMixin {
    @Unique private boolean aiVillages$held;

    @Inject(method="customServerAiStep",at=@At("HEAD"),cancellable=true)
    private void aiVillages$planOwnsBrain(ServerLevel level,CallbackInfo ci) {
        var villager=(Villager)(Object)this;
        boolean controlled=AiVillages.controls(villager);
        if(!controlled && !AiVillages.occupied(villager)){aiVillages$held=false;return;}
        // A brain path from before the job would wander the citizen; stop it once, before any job path starts.
        if(!aiVillages$held && !controlled)villager.getNavigation().stop();
        aiVillages$held=true;ci.cancel();
    }
    /** Villager overrides Mob pickup; prevent this native path from bypassing custody. */
    @Inject(method="pickUpItem",at=@At("HEAD"),cancellable=true,require=0)
    private void cognitivecraft$gatewayOwnsVillagerPickup(ServerLevel level,ItemEntity item,CallbackInfo ci) {
        if(AiVillages.gatewayControls((Villager)(Object)this))ci.cancel();
    }
}
