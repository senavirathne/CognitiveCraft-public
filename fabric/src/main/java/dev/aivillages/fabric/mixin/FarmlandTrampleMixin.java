package dev.aivillages.fabric.mixin;

import dev.aivillages.fabric.AiVillages;
import net.minecraft.core.BlockPos;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.FarmlandBlock;
import net.minecraft.world.level.block.state.BlockState;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

/** Citizens never trample farmland: a jump onto a field must not pop crops that work depends on. */
@Mixin(FarmlandBlock.class)
public abstract class FarmlandTrampleMixin {
    @Inject(method = "turnToBaseBlock", at = @At("HEAD"), cancellable = true)
    private void cognitivecraft$citizensKeepFarmland(Entity entity, BlockState state, Level level, BlockPos pos, CallbackInfo ci) {
        if (AiVillages.citizen(entity)) ci.cancel();
    }
}
