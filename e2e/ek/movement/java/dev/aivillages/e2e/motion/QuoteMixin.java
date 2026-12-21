package dev.aivillages.e2e.motion;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.production.planning.PlanningModel.*;
import dev.aivillages.core.kernel.runtime.activity.ActivityRuntime;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;
import dev.aivillages.fabric.MovementWitness;
import java.util.Map;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.*;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

@Mixin(value=ProductionActivityPlanner.class, remap=false)
abstract class QuoteMixin {
    @Inject(method="authoritative", at=@At("RETURN"))
    private static void witnessQuote(Jobs.Job root, Snapshot frame, Budgets.Limits remaining,
            SegmentProposal proposed, int planned, CallbackInfoReturnable<ActivityRuntime.Proposal> result) {
        MovementWitness.progress("quote", Map.of("root", root.id(), "revision", root.revision(),
                "proposal", result.getReturnValue().id(), "quote", proposed.requestedAllowance(),
                "approach", frame.approach(), "remaining", remaining, "published", result.getReturnValue().allowance()));
    }
}
