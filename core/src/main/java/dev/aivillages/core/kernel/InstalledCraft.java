package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.production.BatchQuantities;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.runtime.activity.ActivityRecipeEvidence;
import java.util.*;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.GatewayPrimitives.Operation;
import static dev.aivillages.core.kernel.ResourceDelivery.*;

/** One family contract. Its method never receives an ingredient, recipe selector or slot. */
public final class InstalledCraft {
    private InstalledCraft() {}
    public static final CapabilityId ID = new CapabilityId("cognitivecraft:craft_installed", 1);
    public static final CapabilityId CHOICE = new CapabilityId(ID.name(), 2);
    public static final int MAX_BATCHES = 8;
    public static final CapabilitySpec SPEC = new CapabilitySpec(ID, List.of(
            new Parameter("actor", Type.ACTOR, 0, 0), new Parameter("amount", Type.INT, 1, 64),
            new Parameter("source", Type.CONTAINER, 0, 0), new Parameter("destination", Type.CONTAINER, 0, 0),
            new Parameter("worksite", Type.FACILITY, 0, 0), new Parameter("batches", Type.INT, 1, MAX_BATCHES),
            new Parameter("order", Type.CRAFT, 0, 0)), Type.INT, OakPlankProduction.SPEC.effects(),
            Completion.ATTRIBUTABLE_TRANSFORMATION_DELIVERY);

    public static List<Operation> operations() {
        return List.of(Operation.OBSERVE_RECIPE, Operation.MOVE_TO_INPUT, Operation.WITHDRAW_INGREDIENTS,
                Operation.MOVE_TO_WORKSITE, Operation.CRAFT_BATCH, Operation.MOVE_TO_DESTINATION, Operation.TRANSFER_OUTPUT);
    }

    /** Small immutable commitment to a *server-discovered* exact choice. Rechecked on dispatch.
     * Only Jobs may deserialize it. The IR has no way to construct a commitment. */
    public record Order(ItemIdentity output, String recipe, int inputs, int units, boolean table,
                        String digest, ContainerRef second) implements Value {
        public Order {
            Objects.requireNonNull(output);
            if (output.id().equals("minecraft:air") || inputs < 1 || inputs > (table ? 9 : 4)
                    || units < 1 || units > 64 || !RecipeTransaction.hash(digest))
                throw new IllegalArgumentException("Ordinary crafting bounds");
            new ItemIdentity(recipe, "default");
        }
        @Override public Type type() { return Type.CRAFT; }
        public static Order of(RecipeChoice choice, ContainerRef second) {
            if (!CHOICE.equals(choice.capability())) throw new IllegalArgumentException("Installed choice");
            return new Order(new ItemIdentity(choice.result().id(), "default"), choice.recipe(),
                    choice.batch(0).bindings().size(), choice.resultCount(), choice.facility() != null,
                    choice.digest(), second);
        }
        public BatchQuantities quantities(long demand) {
            return BatchQuantities.project(demand, units, 64, MAX_BATCHES, BatchQuantities.Role.ROOT);
        }
        Map<String,Object> fields() {
            var data = new LinkedHashMap<String,Object>();
            data.put("output", output.id()); data.put("recipe", recipe);
            data.put("inputs", (long)inputs); data.put("units", (long)units);
            data.put("table", table); data.put("digest", digest);
            if (second != null) data.put("second", RecipeChoice.container(second));
            return data;
        }
        static Order read(Map<String,Object> row) throws StrictJson.Invalid {
            ContainerRef extra = null;
            if (row.containsKey("second")) {
                Outcomes.exact(row,"type","output","recipe","inputs","units","table","digest","second");
                var box = Outcomes.object(row,"second","$");
                Outcomes.exact(box,"dimension","x","y","z");
                extra = new ContainerRef(Outcomes.string(box,"dimension","$"), number(box,"x"), number(box,"y"), number(box,"z"));
            } else Outcomes.exact(row,"type","output","recipe","inputs","units","table","digest");
            return new Order(new ItemIdentity(Outcomes.string(row,"output","$"),"default"), Outcomes.string(row,"recipe","$"),
                    number(row,"inputs"), number(row,"units"), Outcomes.bool(row,"table","$"),
                    Outcomes.string(row,"digest","$"), extra);
        }
        private static int number(Map<String,Object> row, String key) throws StrictJson.Invalid {
            return Math.toIntExact(Outcomes.number(row,key,"$"));
        }
    }
    public static Order order(CapabilityRequest request) { return (Order)request.arguments().get("order"); }
    public static FacilityRef worksite(CapabilityRequest request) { return ((FacilityValue)request.arguments().get("worksite")).value(); }
    public static boolean valid(CapabilityRequest request) {
        try {
            var args=request.arguments();
            var order=order(request);
            var from=((ContainerValue)args.get("source")).value();
            var dest=((ContainerValue)args.get("destination")).value();
            var site=worksite(request);
            return ID.equals(request.capability()) && args.size()==SPEC.parameters().size()
                    && args.get("actor") instanceof ActorValue actor && actor.value().dimension().equals(from.dimension())
                    && from.dimension().equals(site.dimension()) && from.dimension().equals(dest.dimension()) && !from.equals(dest)
                    && (order.second()==null || from.dimension().equals(order.second().dimension())
                        && !from.equals(order.second()) && !dest.equals(order.second()))
                    && (order.table() || site.equals(new FacilityRef(from.dimension(),from.x(),from.y(),from.z())))
                    && new IntValue(order.quantities(((IntValue)args.get("amount")).value()).batches()).equals(args.get("batches"));
        } catch (RuntimeException invalid) { return false; }
    }
    public static ValidatedRequest exact(ValidatedRequest bound) {
        if (!valid(bound.request())) throw new IllegalArgumentException("Installed request");
        return new ValidatedRequest(new CapabilityRequest(CHOICE,bound.request().arguments()),bound.context(),bound.observation());
    }
    public static long units(CapabilityRequest request, int batch, Stage phase) {
        var order=order(request);
        long demand=((IntValue)request.arguments().get("amount")).value();
        if (batch<0 || batch>=order.quantities(demand).batches()) throw new IllegalArgumentException("Batch index");
        return switch (phase) {
            case WITHDRAW -> order.inputs();
            case CRAFT -> order.units();
            case DEPOSIT -> Math.min(order.units(), demand - (long)batch*order.units());
            default -> throw new IllegalArgumentException("Not a recipe phase");
        };
    }
    public static boolean matches(ValidatedRequest bound, UUID run, Receipt r) {
        return valid(bound.request()) && ActivityRecipeEvidence.boundReceipt(bound,run,r)
                && run.equals(r.choice().step()) && r.choice().choiceDigest().equals(order(bound.request()).digest())
                && r.quantity()==units(bound.request(),r.choice().batch(),r.stage());
    }
    /** Direct executions and live research trials are journalled under their actual Jobs attempt.
     * Activity steps additionally check their full choice and allocation in ActivityRecipeEvidence. */
    public static long quantity(ValidatedRequest bound, UUID run, List<Receipt> rows) {
        if (!valid(bound.request()) || rows.size()>3*MAX_BATCHES) throw new IllegalArgumentException("Craft evidence");
        return ActivityRecipeEvidence.phases(rows, r -> matches(bound,run,r),
                (batch,stage) -> units(bound.request(),batch,stage));
    }
}
