package dev.aivillages.e2e.motion;

import dev.aivillages.core.kernel.BoundedSkillExecutor;
import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Contracts.RunCorrelation;
import dev.aivillages.core.kernel.Outcomes.*;
import dev.aivillages.fabric.MovementWitness;
import java.util.Map;
import org.spongepowered.asm.mixin.*;
import org.spongepowered.asm.mixin.injection.*;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(value=BoundedSkillExecutor.Run.class, remap=false)
abstract class UsageMixin {
    @Shadow @Final private Budgets.ExecutionLimits limits;
    @Shadow @Final private Budgets.Ledger usage;
    @Shadow @Final private RunCorrelation correlation;
    @Shadow private long lastTick;

    // The early return when a finished run is closed again is not a new result.
    @Inject(method="finish", at=@At("TAIL"))
    private void witnessUsage(ExecutionStatus status, Reason reason, CallbackInfo ci) {
        MovementWitness.progress("finished", Map.of("run", correlation.runId(), "tick", lastTick,
                "status", status, "reason", String.valueOf(reason), "limits", limits, "usage", usage.snapshot()));
    }
}
