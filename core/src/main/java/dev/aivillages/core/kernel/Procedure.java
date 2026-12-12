package dev.aivillages.core.kernel;

import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.SkillIr.*;

/** Two requested full-batch products, one supplied store and one material dependency.
 * The contract names results. Only an admitted program selects methods and orders calls. */
public final class Procedure {
    private Procedure() {}
    /** The interpreter waits for acknowledged release before it can acquire the next workspace. */
    public interface Gateway extends GatewayPort {
        boolean released(UUID run);
        ActionHandle startChild(ValidatedRequest child, RunCorrelation pin, PrimitiveRequirement operation,
                                Map<String, Value> arguments, Budgets.Ledger usage, Handoff handoff);
    }

    /** In-memory only. Created per run, captured by the native writer, consumed by the next call.
     * A journal cannot reconstruct the live slot identities after a restart. */
    public static final class Handoff {
        private ResourceDelivery.Receipt observed, input;
        private java.util.function.BooleanSupplier unchanged;

        Handoff() {}
        void capture(ResourceDelivery.Receipt row, java.util.function.BooleanSupplier check) {
            if (observed != null || row.stage() != ResourceDelivery.Stage.DEPOSIT || row.transformation() == null)
                throw new IllegalStateException("Unexpected intermediate deposit");
            observed = row;
            unchanged = Objects.requireNonNull(check);
        }
        void bind(ResourceDelivery.Receipt receipt) {
            if (input != null || !receipt.equals(observed)) throw new IllegalStateException("Unwitnessed deposit");
            input = receipt;
        }
        ResourceDelivery.Receipt input() { return input; }
        // Retained terminal records must not keep native containers or their world alive.
        void close() { unchanged = null; }
        boolean current() {
            if (input == null || unchanged == null) return false;
            try { return unchanged.getAsBoolean(); }
            catch (RuntimeException unavailable) { return false; }
        }
    }
    private static final String PREFIX = "cognitivecraft:procedure/";
    private static final Set<String> ARGUMENTS = Set.of("actor", "amount", "source", "destination", "other");

    public record Role(String target, RecipeProduction.Definition recipe) {
        public CapabilityId capability() { return recipe.spec().id(); }
        public int units() { return recipe.outputPerBatch(); }
        public boolean supplies(Role consumer) {
            return recipe.output().equals(consumer.recipe().input()) && units() >= consumer.recipe().inputPerBatch();
        }
    }
    public record Goal(Role left, Role right) {
        public Goal {
            if (!left.target().equals("destination") || !right.target().equals("other")
                    || left.supplies(right) == right.supplies(left))
                throw new IllegalArgumentException("Expected two distinct roles joined by one material");
        }
        public List<Role> roles() { return List.of(left, right); }
        public Role role(CapabilityId id) {
            return roles().stream().filter(r -> r.capability().equals(id)).findFirst().orElseThrow();
        }
        public String input(Role role) {
            return roles().stream().filter(r -> r.supplies(role)).map(Role::target).findFirst().orElse("source");
        }
        public CapabilityRequest project(CapabilityRequest request, Role role) {
            var values = request.arguments();
            return new CapabilityRequest(role.capability(), Map.of("actor", values.get("actor"),
                    "amount", new IntValue(role.units()), "source", values.get(input(role)),
                    "destination", values.get(role.target())));
        }
    }

    private static Role role(String target, String output) {
        if (!output.matches("[a-z0-9_]{1,36}")) throw new IllegalArgumentException("Invalid outcome");
        var recipe = RecipeProduction.recipe("minecraft:" + output);
        if (!recipe.output().id().equals("minecraft:" + output) || recipe.totalInputs() != recipe.inputPerBatch()
                || recipe.spec().parameters().size() != 4)
            throw new IllegalArgumentException("One ingredient and two storage endpoints required");
        return new Role(target, recipe);
    }
    public static boolean is(CapabilityId id) { return id != null && id.name().startsWith(PREFIX); }
    public static Goal goal(CapabilityId id) {
        if (!is(id) || id.version() != 1) throw new IllegalArgumentException("Unknown procedure");
        String[] outputs = id.name().substring(PREFIX.length()).split("/", -1);
        if (outputs.length != 2) throw new IllegalArgumentException("Expected two products");
        return new Goal(role("destination", outputs[0]), role("other", outputs[1]));
    }
    public static Optional<CapabilitySpec> spec(CapabilityId id) {
        if (!is(id)) return Optional.empty();
        try {
            var effects = EnumSet.noneOf(Effect.class);
            for (var role : goal(id).roles()) effects.addAll(role.recipe().spec().effects());
            return Optional.of(new CapabilitySpec(id, List.of(new Parameter("actor", Type.ACTOR, 0, 0),
                    new Parameter("amount", Type.INT, 2, 2), new Parameter("source", Type.CONTAINER, 0, 0),
                    new Parameter("destination", Type.CONTAINER, 0, 0), new Parameter("other", Type.CONTAINER, 0, 0)),
                    Type.INT, effects, Completion.ALL_CHILDREN));
        } catch (IllegalArgumentException unknown) { return Optional.empty(); }
    }
    public static CapabilityRequest request(ActorRef actor, ContainerRef source, String left, ContainerRef leftStore,
                                            String right, ContainerRef rightStore) {
        if (left == null || right == null) throw new IllegalArgumentException("Two outcomes required");
        // The request is a set of (product, store) pairs. Descending lexical order preserves
        // the existing public key. The proposed program still determines execution order.
        if (left.compareTo(right) < 0) return request(actor, source, right, rightStore, left, leftStore);
        var request = new CapabilityRequest(new CapabilityId(PREFIX + left + "/" + right, 1),
                Map.of("actor", new ActorValue(actor), "amount", new IntValue(2), "source", new ContainerValue(source),
                        "destination", new ContainerValue(leftStore), "other", new ContainerValue(rightStore)));
        if (!valid(request)) throw new IllegalArgumentException("Invalid procedure bindings");
        return request;
    }
    public static boolean valid(CapabilityRequest request) {
        var a = request.arguments();
        if (!a.keySet().equals(ARGUMENTS) || !new IntValue(2).equals(a.get("amount"))
                || !(a.get("actor") instanceof ActorValue actor) || spec(request.capability()).isEmpty()) return false;
        var stores = new HashSet<ContainerRef>();
        for (String name : List.of("source", "destination", "other"))
            if (!(a.get(name) instanceof ContainerValue box) || !actor.value().dimension().equals(box.value().dimension())
                    || !stores.add(box.value())) return false;
        return true;
    }

    /** Validate the actual calls, including order and parameter identity, at compile and reload. */
    static boolean covers(CapabilityId id, List<Node> body) {
        Goal goal = goal(id);
        if (body.size() != 3 || !(body.getLast() instanceof Result result)
                || !result.value().equals(new ParameterExpr("amount", Type.INT))) return false;
        var available = new HashSet<>(Set.of("source"));
        for (var node : body.subList(0, 2)) {
            if (!(node instanceof Call call) || call.artifactRef() == null) return false;
            var action = call.artifactRef().capability();
            var role = goal.roles().stream().filter(r -> r.capability().equals(action)).findFirst().orElse(null);
            if (role == null || !available.contains(goal.input(role)) || !available.add(role.target())) return false;
            if (!call.arguments().equals(Map.of("actor", new ParameterExpr("actor", Type.ACTOR),
                    "amount", new IntegerExpr(role.units()), "source", new ParameterExpr(goal.input(role), Type.CONTAINER),
                    "destination", new ParameterExpr(role.target(), Type.CONTAINER)))) return false;
        }
        return true;
    }
    public static ValidatedRequest child(ValidatedRequest root, CapabilityId id) {
        var goal = goal(root.request().capability());
        return new ValidatedRequest(goal.project(root.request(), goal.role(id)), root.context(), root.observation());
    }
    public static boolean matches(ValidatedRequest root, UUID run, ResourceDelivery.Receipt receipt) {
        if (!valid(root.request()) || receipt.choice() != null) return false;
        return goal(root.request().capability()).roles().stream()
                .anyMatch(r -> TransformationDelivery.matches(child(root, r.capability()), run, receipt));
    }

    /** Count whole obligations only. Each must have its own complete native transformation lineage.
     * An interrupted prefix retains its actual receipts, including a single withdrawal or craft. */
    public static long quantity(ValidatedRequest root, UUID run, List<ResourceDelivery.Receipt> evidence) {
        if (!valid(root.request()) || evidence.size() > 6) throw new IllegalArgumentException("Invalid procedure");
        var goal = goal(root.request().capability());
        var delivered = new HashSet<>(Set.of("source"));
        var receipts = new HashSet<UUID>();
        var operations = new HashSet<UUID>();
        var batches = new HashSet<UUID>();
        int count = 0;
        for (int i = 0; i < evidence.size(); i += 3) {
            var slice = evidence.subList(i, Math.min(i + 3, evidence.size()));
            var first = slice.getFirst();
            if (i > 0) {
                var previous = evidence.get(i - 1);
                if (first.transformation() == null || !ResourceLeases.point(previous.destination()).equals(first.source())
                        || !first.item().equals(previous.item())
                        || !previous.transformation().destinationIdentity().equals(first.transformation().sourceIdentity())
                        || !previous.transformation().custodyAfter().equals(first.transformation().custodyBefore()))
                    throw new IllegalArgumentException("Lost custody between obligations");
            }
            var role = goal.roles().stream().filter(r -> TransformationDelivery.matches(
                    child(root, r.capability()), run, first)).findFirst().orElseThrow(
                    () -> new IllegalArgumentException("Unbound receipt"));
            if (!delivered.contains(goal.input(role)) || delivered.contains(role.target())
                    || !batches.add(first.batchId())) throw new IllegalArgumentException("Invalid material dependency");
            for (var row : slice) {
                if (row.choice() != null || !first.batchId().equals(row.batchId())
                        || !receipts.add(row.receiptId()) || !operations.add(row.operationId()))
                    throw new IllegalArgumentException("Reused effect");
            }
            long units = TransformationDelivery.quantity(child(root, role.capability()), run, slice);
            if (slice.size() == 3) {
                if (units != role.units()) throw new IllegalArgumentException("Incomplete output");
                delivered.add(role.target());
                count++;
            }
        }
        return count;
    }
}
