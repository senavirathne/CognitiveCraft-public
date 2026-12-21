package dev.aivillages.e2e.motion;

import dev.aivillages.fabric.MovementWitness;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.ai.navigation.PathNavigation;
import net.minecraft.world.level.pathfinder.Path;
import org.spongepowered.asm.mixin.*;
import org.spongepowered.asm.mixin.injection.*;
import org.spongepowered.asm.mixin.injection.callback.*;

@Mixin(PathNavigation.class)
abstract class NavigationMixin {
    @Shadow @Final protected Mob mob;

    @Inject(method="moveTo(Lnet/minecraft/world/level/pathfinder/Path;D)Z", at=@At("RETURN"))
    private void witnessStart(Path path, double speed, CallbackInfoReturnable<Boolean> result) {
        MovementWitness.record(mob, "start", result.getReturnValueZ());
    }

    @Inject(method="stop", at=@At("HEAD"))
    private void witnessStop(CallbackInfo ci) {
        MovementWitness.record(mob, "stop", true);
    }

    @Inject(method="tick", at=@At("HEAD"))
    private void witnessTick(CallbackInfo ci) {
        MovementWitness.record(mob, "tick", true);
    }
}
