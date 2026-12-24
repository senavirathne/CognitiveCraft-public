package dev.aivillages.core.kernel;

import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.GatewayPrimitives.Operation;

/** Bind one exact item throughout a harvest. The native world verifies its eligibility. */
public final class LogAcquisition {
    public static final CapabilityId ID = new CapabilityId("cognitivecraft:deliver_logs", 1);
    public static final CapabilitySpec SPEC = new CapabilitySpec(ID, List.of(
            new Parameter("actor", Type.ACTOR, 0, 0), new Parameter("amount", Type.INT, 1, OakLogDelivery.MAX_AMOUNT),
            new Parameter("source", Type.AREA, 0, 0), new Parameter("destination", Type.CONTAINER, 0, 0),
            new Parameter("material", Type.LOG_MATERIAL, 0, 0)), Type.INT, OakLogDelivery.SPEC.effects(),
            Completion.ATTRIBUTABLE_RESOURCE_DELIVERY);
    private static final java.util.regex.Pattern KEY = java.util.regex.Pattern.compile("minecraft:[a-z0-9_]{1,96}");
    private LogAcquisition() { }

    /** A syntactic limit for a recorded item. It cannot grant permission to break a block. */
    public static boolean itemKey(String id) {
        return id != null && KEY.matcher(id).matches() && !ResourceDelivery.WHEAT.id().equals(id);
    }
    public record Material(String item) implements Value {
        public Material {
            if (!itemKey(item)) throw new IllegalArgumentException("Invalid material key");
        }
        @Override public Type type() { return Type.LOG_MATERIAL; }
    }

    public static ResourceDelivery.ItemIdentity item(CapabilityRequest request) {
        if (!ID.equals(request.capability())) return item(request.capability());
        if (!(request.arguments().get("material") instanceof Material material))
            throw new IllegalArgumentException("Missing bound material");
        return new ResourceDelivery.ItemIdentity(material.item(), "default");
    }
    /** A terminal command remains provenance. Only closed, effect-free environmental
     * attempts can relinquish execution to the existing owner of this same job. */
    public static boolean canReconsider(Jobs.Job job) {
        var request=job.request().request();
        // The owner publishes READY before assigning the next generation. A
        // restart at that boundary still needs the original material and worker.
        boolean pending=job.state()==Jobs.State.WAITING && job.reason()==Outcomes.Reason.RESOURCE_MISSING
                || job.state()==Jobs.State.READY && job.reason()==null;
        if (!pending || !ID.equals(request.capability()) || job.parent()!=null || job.activity()!=null
                || job.assistance()!=null || job.preparation()!=null || job.cancellationOutcome()!=null || job.attempts().isEmpty()
                || !job.dependencies().isEmpty() || !job.children().isEmpty()
                || !job.attempts().getFirst().id().equals(job.submissionId())) return false;
        ArtifactRef pin=null;
        for (var attempt : job.attempts()) {
            if (attempt.open() || attempt.cancellationDeliveries()!=0 || attempt.credited()!=0 || attempt.effects()!=0
                    || !attempt.resourceReceipts().isEmpty() || !attempt.receipts().isEmpty()
                    || !request.equals(attempt.bound().request()) || attempt.executions().size()!=1
                    || attempt.terminal().status()!=Outcomes.ExecutionStatus.BLOCKED
                    || attempt.terminal().committedEffects()!=0
                    || attempt.terminal().reason()!=Outcomes.Reason.RESOURCE_MISSING) return false;
            var execution=attempt.executions().getFirst();
            if (!ID.equals(execution.artifact().capability()) || execution.pinned().size()!=1
                    || !execution.runId().equals(attempt.id()) || pin!=null && !pin.equals(execution.artifact())) return false;
            pin=execution.artifact();
        }
        return true;
    }

    public static boolean is(CapabilityId id) { return ID.equals(id) || OakLogDelivery.ID.equals(id) || BirchLogDelivery.ID.equals(id); }
    public static boolean log(ResourceDelivery.ItemIdentity item) {
        return ResourceDelivery.OAK_LOG.equals(item) || ResourceDelivery.BIRCH_LOG.equals(item);
    }
    public static CapabilitySpec spec(CapabilityId id) {
        if (ID.equals(id)) return SPEC;
        if (OakLogDelivery.ID.equals(id)) return OakLogDelivery.SPEC;
        if (BirchLogDelivery.ID.equals(id)) return BirchLogDelivery.SPEC;
        throw new IllegalArgumentException("Unsupported log capability");
    }
    public static ResourceDelivery.ItemIdentity item(CapabilityId id) {
        if (ID.equals(id)) throw new IllegalArgumentException("The request binds the material");
        spec(id);
        return BirchLogDelivery.ID.equals(id) ? ResourceDelivery.BIRCH_LOG : ResourceDelivery.OAK_LOG;
    }
    public static String count(CapabilityId id) { return ID.equals(id) ? "requested_logs" : BirchLogDelivery.ID.equals(id) ? "birch_logs" : "oak_logs"; }
    public static boolean permits(CapabilityId id, Operation op) {
        return is(id) && (op == Operation.MOVE_TO_DESTINATION || (ID.equals(id) ? op.boundLog() : BirchLogDelivery.ID.equals(id) ? op.birchLog() : op.oak()));
    }
    public static List<Operation> operations(CapabilityId id) {
        if (ID.equals(id)) return List.of(Operation.APPROACH_LOG, Operation.HARVEST_NEXT_LOG,
                Operation.OBSERVE_LOG_INVENTORY, Operation.PICKUP_TRACKED_LOGS, Operation.MOVE_TO_DESTINATION,
                Operation.TRANSFER_LOGS);
        spec(id);
        return BirchLogDelivery.ID.equals(id)
                ? List.of(Operation.APPROACH_BIRCH_LOG, Operation.HARVEST_NEXT_BIRCH_LOG, Operation.OBSERVE_BIRCH_INVENTORY,
                    Operation.PICKUP_TRACKED_BIRCH_LOGS, Operation.MOVE_TO_DESTINATION, Operation.TRANSFER_BIRCH_LOGS)
                : List.of(Operation.APPROACH_OAK_LOG, Operation.HARVEST_NEXT_OAK_LOG, Operation.OBSERVE_OAK_INVENTORY,
                    Operation.PICKUP_TRACKED_OAK_LOGS, Operation.MOVE_TO_DESTINATION, Operation.TRANSFER_OAK_LOGS);
    }
    public static ResourceLeases.Resource blocks(UUID world, CapabilityRequest request, Cuboid area) {
        if (!ID.equals(request.capability())) return blocks(world, request.capability(), area);
        return new ResourceLeases.Resource(world, ResourceLeases.Kind.STOCK, area, item(request).id(),
                ResourceLeases.Resource.BOUND_LOG_BLOCKS);
    }
    public static ResourceLeases.Resource blocks(UUID world, CapabilityId id, Cuboid area) {
        return new ResourceLeases.Resource(world, ResourceLeases.Kind.STOCK, area, item(id).id(), -2);
    }
}
