package dev.aivillages.core.kernel;

import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;

/** Additive item-delivery evidence. CropDelivery v1 keeps its original wheat semantics. */
public final class ResourceDelivery {
    public static final int RECEIPT_SCHEMA = 1, MAX_RECEIPTS = 64;
    private static final java.util.regex.Pattern IDENTIFIER=java.util.regex.Pattern.compile("[a-z0-9_.-]+:[a-z0-9_/.-]{1,96}");
    private ResourceDelivery() { }

    /** A bounded data identity, never an executable selector. Only default components are supported. */
    public record ItemIdentity(String id, String components) {
        public ItemIdentity {
            if (id == null || id.length() > 128 || !IDENTIFIER.matcher(id).matches()
                    || !"default".equals(components)) throw new IllegalArgumentException("Item identity/components");
        }
    }
    public static final ItemIdentity BIRCH_LOG = new ItemIdentity("minecraft:birch_log", "default");
    public static final ItemIdentity BIRCH_PLANKS = new ItemIdentity("minecraft:birch_planks", "default");
    public static final ItemIdentity OAK_LOG = new ItemIdentity("minecraft:oak_log", "default");
    public static final ItemIdentity WHEAT = new ItemIdentity("minecraft:wheat", "default");
    public static final ItemIdentity OAK_PLANKS = new ItemIdentity("minecraft:oak_planks", "default");
    public static final ItemIdentity STICK = new ItemIdentity("minecraft:stick", "default");
    public static final ItemIdentity WOODEN_AXE=new ItemIdentity("minecraft:wooden_axe","default");
    public static final ItemIdentity CRAFTING_TABLE=new ItemIdentity("minecraft:crafting_table","default");
    public enum Stage { HARVEST, PICKUP, DEPOSIT, WITHDRAW, CRAFT, PLACE }
    public record BlockPosition(String dimension,int x,int y,int z) {
        public BlockPosition { new Cuboid(dimension,x,y,z,x,y,z); }
        public boolean inside(Cuboid a) {
            return dimension.equals(a.dimension()) && x>=a.minX() && x<=a.maxX()
                    && y>=a.minY() && y<=a.maxY() && z>=a.minZ() && z<=a.maxZ();
        }
    }

    /** Binds one acknowledged exact-choice phase to its original Jobs and native journal identities. */
    public record ChoiceWitness(UUID root, UUID step, UUID attempt, long generation, String choiceDigest,
                                int batch, UUID journalToken, String custodyBefore, String custodyAfter) {
        public ChoiceWitness {
            Objects.requireNonNull(root); Objects.requireNonNull(step); Objects.requireNonNull(attempt);
            Objects.requireNonNull(journalToken);
            if (generation < 1 || batch < 0 || batch > 15 || !RecipeTransaction.hash(choiceDigest)
                    || !RecipeTransaction.hash(custodyBefore) || !RecipeTransaction.hash(custodyAfter))
                throw new IllegalArgumentException("Exact-choice phase witness");
        }
    }

    /** Issued by the gateway and retained by its existing execution/Jobs owners, never accepted from IR. */
    public record Receipt(UUID receiptId, TrustedContext origin, UUID runId, UUID operationId, UUID batchId,
                          ActorRef actor, Cuboid source, ContainerRef destination, ItemIdentity item,
                          Stage stage, long quantity, BlockPosition sourceBlock, List<UUID> dropIds,
                          RecipeTransaction.Transformation transformation,PlacementTransaction.Evidence placement,
                          ChoiceWitness choice) {
        public Receipt(UUID receiptId, TrustedContext origin, UUID runId, UUID operationId, UUID batchId,
                       ActorRef actor, Cuboid source, ContainerRef destination, ItemIdentity item,
                       Stage stage, long quantity, BlockPosition sourceBlock, List<UUID> dropIds,
                       RecipeTransaction.Transformation transformation, PlacementTransaction.Evidence placement) {
            this(receiptId,origin,runId,operationId,batchId,actor,source,destination,item,stage,quantity,sourceBlock,
                    dropIds,transformation,placement,null);
        }
        public Receipt(UUID receiptId,TrustedContext origin,UUID runId,UUID operationId,UUID batchId,
                       ActorRef actor,Cuboid source,ContainerRef destination,ItemIdentity item,Stage stage,long quantity,
                       BlockPosition sourceBlock,List<UUID> dropIds,RecipeTransaction.Transformation transformation) {
            this(receiptId,origin,runId,operationId,batchId,actor,source,destination,item,stage,quantity,sourceBlock,dropIds,transformation,null);
        }
        public Receipt(UUID receiptId, TrustedContext origin, UUID runId, UUID operationId, UUID batchId,
                       ActorRef actor, Cuboid source, ContainerRef destination, ItemIdentity item,
                       Stage stage, long quantity, BlockPosition sourceBlock, List<UUID> dropIds) {
            this(receiptId,origin,runId,operationId,batchId,actor,source,destination,item,stage,quantity,sourceBlock,dropIds,null);
        }
        public Receipt {
            Objects.requireNonNull(receiptId); Objects.requireNonNull(origin); Objects.requireNonNull(runId);
            Objects.requireNonNull(operationId); Objects.requireNonNull(batchId); Objects.requireNonNull(actor);
            Objects.requireNonNull(source); Objects.requireNonNull(destination); Objects.requireNonNull(item);
            Objects.requireNonNull(stage);
            Objects.requireNonNull(sourceBlock); dropIds=List.copyOf(dropIds);
            if (quantity < 1 || quantity > 64 || !actor.dimension().equals(source.dimension())
                    || !actor.dimension().equals(destination.dimension()) || !sourceBlock.inside(source)
                    || (choice!=null ? transformation!=null || placement!=null || !dropIds.isEmpty()
                            || stage!=Stage.WITHDRAW && stage!=Stage.CRAFT && stage!=Stage.DEPOSIT
                    : placement!=null ? transformation!=null || !dropIds.isEmpty() || quantity!=1 || !item.equals(CRAFTING_TABLE)
                        || stage!=Stage.WITHDRAW && stage!=Stage.PLACE
                        || !placement.target().dimension().equals(actor.dimension())
                        || stage==Stage.WITHDRAW && !placement.blockState().equals("minecraft:air")
                        || stage==Stage.PLACE && !placement.blockState().equals("minecraft:crafting_table")
                    : transformation==null ? dropIds.isEmpty() || stage==Stage.WITHDRAW || stage==Stage.CRAFT || stage==Stage.PLACE
                    : !dropIds.isEmpty() || (stage!=Stage.WITHDRAW && stage!=Stage.CRAFT && stage!=Stage.DEPOSIT))
                    || dropIds.size()>64 || new HashSet<>(dropIds).size()!=dropIds.size())
                throw new IllegalArgumentException("Resource receipt");
        }
    }

    public static boolean isDelivery(CapabilityId id) {
        return CropDelivery.ID.equals(id) || resource(id);
    }
    public static boolean resource(CapabilityId id) {
        return Procedure.spec(id).isPresent() || LogAcquisition.is(id) || RecipeProduction.executable(id) || CraftingTablePlacement.is(id);
    }
    public static Optional<CapabilitySpec> spec(CapabilityId id) {
        if (Procedure.is(id)) return Procedure.spec(id);
        return CraftingTablePlacement.is(id) ? Optional.of(CraftingTablePlacement.SPEC) : id.equals(CropDelivery.ID) ? Optional.of(CropDelivery.SPEC)
                : LogAcquisition.is(id) ? Optional.of(LogAcquisition.spec(id))
                : RecipeProduction.executable(id) ? Optional.of(RecipeProduction.spec(id)) : Optional.empty();
    }
    public static boolean completed(ValidatedRequest bound, UUID run, List<CropDelivery.CropReceipt> crops,
                                    List<Receipt> resources) {
        if (Procedure.is(bound.request().capability())) {
            try { return crops.isEmpty() && Procedure.quantity(bound, run, resources) == 2; }
            catch (IllegalArgumentException invalid) { return false; }
        }
        if(CraftingTablePlacement.is(bound.request().capability()))return crops.isEmpty() && CraftingTablePlacement.completed(bound,run,resources);
        if (bound.request().capability().equals(CropDelivery.ID))
            return resources.isEmpty() && CropDelivery.completed(bound, run, crops);
        if (LogAcquisition.ID.equals(bound.request().capability())) {
            if (!crops.isEmpty() || !(bound.request().arguments().get("amount") instanceof IntValue amount)
                    || amount.value() < 1 || amount.value() > OakLogDelivery.MAX_AMOUNT) return false;
            try { return quantity(bound,run,resources) == amount.value(); }
            catch (RuntimeException invalid) { return false; }
        }
        if (InstalledCraft.ID.equals(bound.request().capability())) {
            try { return crops.isEmpty() && InstalledCraft.quantity(bound,run,resources)
                    == ((IntValue)bound.request().arguments().get("amount")).value(); }
            catch (RuntimeException invalid) { return false; }
        }
        if (RecipeProduction.additionalPlank(bound.request().capability())) {
            if (!crops.isEmpty()) return false;
            try {
                var amount = ((IntValue)bound.request().arguments().get("amount")).value();
                RecipeProduction.of(bound.request().capability()).batches(amount);
                return TransformationDelivery.quantity(bound, run, resources) == amount;
            } catch (RuntimeException invalid) {
                return false;
            }
        }
        return crops.isEmpty() && (RecipeProduction.is(bound.request().capability())
                ? (bound.request().capability().equals(CraftingTableProduction.ID) ? CraftingTableProduction.completed(bound,run,resources) : bound.request().capability().equals(WoodenAxeProduction.ID) ? WoodenAxeProduction.completed(bound,run,resources) : bound.request().capability().equals(StickProduction.ID) ? StickProduction.completed(bound,run,resources) : bound.request().capability().equals(BirchPlankProduction.ID) ? BirchPlankProduction.completed(bound,run,resources) : OakPlankProduction.completed(bound,run,resources)) : bound.request().capability().equals(BirchLogDelivery.ID) ? BirchLogDelivery.completed(bound,run,resources) : OakLogDelivery.completed(bound, run, resources));
    }

    public static boolean matches(ValidatedRequest bound, UUID run, Receipt r) {
        if(InstalledCraft.ID.equals(bound.request().capability()))return InstalledCraft.matches(bound,run,r);
        if(r.choice()!=null)return false;
        if (Procedure.is(bound.request().capability())) return Procedure.matches(bound, run, r);
        if(CraftingTablePlacement.is(bound.request().capability()))return CraftingTablePlacement.matches(bound,run,r);
        if(RecipeProduction.is(bound.request().capability()))return TransformationDelivery.matches(bound,run,r);
        if(!LogAcquisition.is(bound.request().capability()) || r.transformation()!=null || r.placement()!=null) return false;
        var a = bound.request().arguments();
        return r.origin().equals(bound.context()) && r.runId().equals(run) && r.item().equals(LogAcquisition.item(bound.request()))
                && a.get("actor") instanceof ActorValue actor && actor.value().equals(r.actor())
                && a.get("source") instanceof AreaValue area && area.value().equals(r.source())
                && a.get("destination") instanceof ContainerValue target && target.value().equals(r.destination());
    }

    /** Exact duplicates are idempotent; changed IDs/operation claims and over-pickup/deposit fail closed. */
    public static long quantity(ValidatedRequest bound, UUID run, List<Receipt> receipts) {
        if (Procedure.is(bound.request().capability())) return Procedure.quantity(bound, run, receipts);
        if(CraftingTablePlacement.is(bound.request().capability()))return CraftingTablePlacement.quantity(bound,run,receipts);
        if(InstalledCraft.ID.equals(bound.request().capability()))return InstalledCraft.quantity(bound,run,receipts);
        if(RecipeProduction.is(bound.request().capability()))return TransformationDelivery.quantity(bound,run,receipts);
        if (!LogAcquisition.is(bound.request().capability()) || receipts.size() > MAX_RECEIPTS)
            throw new IllegalArgumentException("Unsupported resource evidence");
        Map<UUID, Receipt> seen = new HashMap<>();
        Map<UUID, long[]> batches = new HashMap<>();
        Map<UUID, Receipt> batchBindings = new HashMap<>();
        Set<UUID> harvests = new HashSet<>();
        Map<UUID,UUID> dropBatches=new HashMap<>();
        Set<String> operations = new HashSet<>();
        for (Receipt r : receipts) {
            if (!matches(bound, run, r)) throw new IllegalArgumentException("Receipt binding");
            Receipt old = seen.putIfAbsent(r.receiptId(), r);
            if (old != null) {
                if (!old.equals(r)) throw new IllegalArgumentException("Changed receipt ID");
                continue;
            }
            // Each oak primitive produces at most one receipt per batch/stage. Transfers issue
            // a separate operation ID per physical item even when a handle transfers several.
            if (!operations.add(r.operationId()+"/"+r.batchId()+"/"+r.stage()))
                throw new IllegalArgumentException("Repeated physical operation");
            var binding=batchBindings.putIfAbsent(r.batchId(),r);
            if (binding!=null && (!binding.sourceBlock().equals(r.sourceBlock()) || !binding.dropIds().equals(r.dropIds())))
                throw new IllegalArgumentException("Changed batch custody");
            if (r.stage()==Stage.HARVEST && !harvests.add(r.batchId()))
                throw new IllegalArgumentException("Repeated harvest batch");
            for(UUID drop:r.dropIds()) {
                UUID oldBatch=dropBatches.putIfAbsent(drop,r.batchId());
                if(oldBatch!=null && !oldBatch.equals(r.batchId())) throw new IllegalArgumentException("Drop assigned twice");
            }
            long[] stages = batches.computeIfAbsent(r.batchId(), ignored -> new long[3]);
            stages[r.stage().ordinal()] = Math.addExact(stages[r.stage().ordinal()], r.quantity());
        }
        long total = 0;
        for (long[] s : batches.values()) {
            if (s[1] > s[0] || s[2] > s[1]) throw new IllegalArgumentException("Unattributable units");
            total = Math.addExact(total, Math.min(s[0], Math.min(s[1], s[2])));
        }
        return total;
    }
    /** Witnesses for two different exact requests over the same area are not interchangeable. */
    public static String sourceIdentity(CapabilityRequest request) {
        String key = sourceArea(request).toString();
        if (LogAcquisition.ID.equals(request.capability())) key += "/" + LogAcquisition.item(request).id();
        return "source:" + UUID.nameUUIDFromBytes(key.getBytes(java.nio.charset.StandardCharsets.UTF_8));
    }

    public static Cuboid sourceArea(CapabilityRequest request) {
        Value source=request.arguments().get("source");
        return source instanceof ContainerValue box ? ResourceLeases.point(box.value()) : ((AreaValue)source).value();
    }
    /** Placement carries a block address here, never an assertion of storage or a facility. */
    public static ContainerRef destinationAddress(CapabilityRequest request) {
        return CraftingTablePlacement.is(request.capability()) ? CraftingTablePlacement.address(request)
                : ((ContainerValue)request.arguments().get("destination")).value();
    }
}
