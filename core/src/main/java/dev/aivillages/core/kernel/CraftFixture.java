package dev.aivillages.core.kernel;

import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.runtime.activity.ActivityRecipeEvidence;
import dev.aivillages.core.kernel.GatewayPrimitives.Operation;
import dev.aivillages.core.kernel.Outcomes.Reason;
import dev.aivillages.core.kernel.ResourceDelivery.Stage;

/** Isolated interpreter check. No fixture receipt can cross the real journal acknowledgement gate. */
final class CraftFixture implements GatewayPort {
    private record Action(RunCorrelation run,Operation operation,Map<String,Value> arguments) {}
    private final ValidatedRequest bound;
    private final Budgets.Ledger usage;
    private final Map<ActionHandle,Action> pending=new HashMap<>();
    private final UUID root=UUID.randomUUID(), attempt=UUID.randomUUID();
    private UUID batch;
    private boolean observed;
    private Operation location;
    private int inputs, outputs, index;
    private String custody=RecipeTransaction.fingerprint("fixture:empty");

    CraftFixture(ValidatedRequest bound,Budgets.Ledger usage) { this.bound=bound; this.usage=usage; }

    public ActionHandle start(ValidatedRequest request,RunCorrelation run,PrimitiveRequirement requirement,
                              Map<String,Value> arguments,Budgets.Ledger ignored) {
        var h=new ActionHandle(UUID.randomUUID(),run.runId());
        if (request.equals(bound)) GatewayPrimitives.instance().operation(requirement)
                .ifPresent(op -> pending.put(h,new Action(run,op,Map.copyOf(arguments))));
        return h;
    }
    public ActionReceipt poll(ActionHandle h) {
        var action=pending.remove(h);
        if (action==null || !InstalledCraft.operations().contains(action.operation())
                || !bound.request().arguments().entrySet().containsAll(action.arguments().entrySet())) return fail(h);
        var op=action.operation();
        if (op==Operation.OBSERVE_RECIPE && !observed) {
            observed=true;
            return success(h);
        }
        if (!observed || index>=((IntValue)bound.request().arguments().get("batches")).value()) return fail(h);
        if (op.signature().effects().contains(Effect.MOVE)) {
            location=op;
            return success(h);
        }
        var order=InstalledCraft.order(bound.request());
        Stage phase;
        if (op==Operation.WITHDRAW_INGREDIENTS && location==Operation.MOVE_TO_INPUT && inputs==0 && outputs==0) {
            phase=Stage.WITHDRAW;
            inputs=order.inputs();
            batch=UUID.randomUUID();
        } else if (op==Operation.CRAFT_BATCH && location==Operation.MOVE_TO_WORKSITE && inputs==order.inputs()) {
            phase=Stage.CRAFT;
            inputs=0;
            outputs=order.units();
        } else if (op==Operation.TRANSFER_OUTPUT && location==Operation.MOVE_TO_DESTINATION && outputs==order.units()) {
            phase=Stage.DEPOSIT;
            outputs-=Math.toIntExact(InstalledCraft.units(bound.request(),index,phase));
        } else return fail(h);
        usage.debit(Budgets.Kind.ATTEMPTED_EFFECTS,1);
        usage.debit(Budgets.Kind.COMMITTED_EFFECTS,1);
        var before=custody;
        custody=RecipeTransaction.fingerprint("fixture:"+index+":"+phase+":"+inputs+":"+outputs);
        var witness=new ResourceDelivery.ChoiceWitness(root,h.runId(),attempt,1,order.digest(),index,UUID.randomUUID(),before,custody);
        long units=InstalledCraft.units(bound.request(),index,phase);
        var r=ActivityRecipeEvidence.receipt(bound,UUID.randomUUID(),h.runId(),h.id(),batch,phase,units,witness);
        if (phase==Stage.DEPOSIT) index++;
        return new ActionReceipt(h,true,1,List.of(),null,new IntValue(units),null,List.of(r));
    }
    private ActionReceipt success(ActionHandle h) {return new ActionReceipt(h,true,0,List.of(),null,new BoolValue(true),null);}
    private ActionReceipt fail(ActionHandle h) {return new ActionReceipt(h,true,0,List.of(),Reason.REQUEST_INVALID);}
    public ActionReceipt cancel(ActionHandle h) {pending.remove(h);return new ActionReceipt(h,true,0,List.of(),Reason.CANCELLED);}
}
