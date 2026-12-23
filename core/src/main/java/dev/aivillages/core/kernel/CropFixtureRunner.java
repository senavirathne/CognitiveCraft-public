package dev.aivillages.core.kernel;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.BooleanSupplier;

import static dev.aivillages.core.kernel.Budgets.Kind;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.GatewayPrimitives.Operation;
import static dev.aivillages.core.kernel.Outcomes.*;

/** Finite, isolated fake crop world. The real trial still uses the server gateway. */
public final class CropFixtureRunner implements ResearchAdmissionController.FixturePort {
    private final BoundedSkillExecutor.ArtifactSource dependencies;
    private final CapabilityCatalog capabilities;
    private final PrimitiveCatalog primitives;
    private final EligibilityPolicy eligibility;
    private final Executor worker;
    private final Clock clock;

    public CropFixtureRunner(BoundedSkillExecutor.ArtifactSource dependencies,
            CapabilityCatalog capabilities, PrimitiveCatalog primitives,
            EligibilityPolicy eligibility, Executor worker, Clock clock) {
        this.dependencies = Objects.requireNonNull(dependencies);
        this.capabilities = Objects.requireNonNull(capabilities);
        this.primitives = Objects.requireNonNull(primitives);
        this.eligibility = Objects.requireNonNull(eligibility);
        this.worker = Objects.requireNonNull(worker);
        this.clock = Objects.requireNonNull(clock);
    }

    @Override public CompletionStage<ResearchAdmissionController.FixtureEvidence> evaluate(
            SkillCompiler.CompiledSkill skill, ValidatedRequest bound,
            Budgets.ResearchLimits limits, Budgets.Ledger usage, BooleanSupplier cancelled) {
        return CompletableFuture.supplyAsync(() -> check(skill, bound, limits, usage, cancelled),
                worker);
    }

    private ResearchAdmissionController.FixtureEvidence check(SkillCompiler.CompiledSkill skill,
            ValidatedRequest bound, Budgets.ResearchLimits limits, Budgets.Ledger usage,
            BooleanSupplier cancelled) {
        long before = usage.snapshot().getOrDefault(Kind.INSTRUCTIONS, 0L);
        ValidatedRequest small = variant(bound, Procedure.is(bound.request().capability()) ? 2 : 1, false);
        ValidatedRequest changed = variant(bound,CraftingTablePlacement.is(bound.request().capability()) ? 1 : (bound.request().capability().equals(WoodenAxeProduction.ID) || bound.request().capability().equals(CraftingTableProduction.ID)) ? 4 : RecipeProduction.is(bound.request().capability()) ? 5 : 2,true);
        int cases = 0;
        for (ValidatedRequest test : List.of(small, changed)) {
            if (cancelled.getAsBoolean())
                return new ResearchAdmissionController.FixtureEvidence(false, null,
                        Reason.CANCELLED, cases, 0);
            Reason failed = run(skill.artifact(), test, limits, usage, cancelled);
            cases++;
            if (failed != null) return new ResearchAdmissionController.FixtureEvidence(false, null,
                    failed, cases, Math.min(4_096, usage.snapshot().getOrDefault(
                            Kind.INSTRUCTIONS, 0L) - before));
        }
        String fact = skill.artifact().descriptor().ref().sha256() + ":" + small.request()
                + ":" + changed.request() + ":two-custody-cases";
        return new ResearchAdmissionController.FixtureEvidence(true,
                new EvidenceRef(sha256(fact), Procedure.is(bound.request().capability()) ? "procedure-fixture:1"
                        : CraftingTablePlacement.is(bound.request().capability()) ? "placement-fixture:1" : RecipeProduction.executable(bound.request().capability()) ? "transformation-fixture:1"
                        : LogAcquisition.is(bound.request().capability()) ? "resource-fixture:1" : "crop-fixture:1",
                        bound.context().scope().worldId().toString()),
                null, cases, Math.min(4_096, usage.snapshot().getOrDefault(
                        Kind.INSTRUCTIONS, 0L) - before));
    }

    private Reason run(SkillArtifact artifact, ValidatedRequest test,
                       Budgets.ResearchLimits limits, Budgets.Ledger usage,
                       BooleanSupplier cancelled) {
        if (cancelled.getAsBoolean()) return Reason.CANCELLED;
        ArtifactRef ref = artifact.descriptor().ref();
        BoundedSkillExecutor.ArtifactSource source = new BoundedSkillExecutor.ArtifactSource() {
            @Override public Optional<SkillArtifact> body(ArtifactRef queried) {
                return ref.equals(queried) ? Optional.of(artifact) : dependencies.body(queried);
            }
            @Override public Optional<AdmissionRecord> admission(ArtifactRef queried) {
                return ref.equals(queried) ? Optional.of(new AdmissionRecord(
                        ref, AdmissionStatus.CANDIDATE, null, null, 0))
                        : dependencies.admission(queried);
            }
            @Override public Optional<Compatibility> compatibility(ArtifactRef queried) {
                return ref.equals(queried) ? Optional.of(new Compatibility(ref,
                        CompatibilityStatus.COMPATIBLE, List.of(), "fixture:1"))
                        : dependencies.compatibility(queried);
            }
        };
        GatewayPort fake = InstalledCraft.ID.equals(test.request().capability()) ? new CraftFixture(test,usage)
                : Procedure.is(test.request().capability()) ? new FakeProcedure(test)
                : CraftingTablePlacement.is(test.request().capability()) ? new FakePlacement(test,usage) : RecipeProduction.is(test.request().capability()) ? new FakePlanks(test,usage) : new FakeCrops(test, usage);
        AtomicLong ticks = new AtomicLong();
        UUID authorization = UUID.randomUUID();
        BoundedSkillExecutor.TrialPermit permit = new BoundedSkillExecutor.TrialPermit(ref,
                test.context(), authorization, limits.total().deadlineEpochMillis());
        BoundedSkillExecutor executor = new BoundedSkillExecutor(source, capabilities, primitives,
                (actor, queried, owner) -> owner.equals(test.context())
                        && eligibility.mayUse(actor, queried, owner),
                (given, request, envelope) -> given.equals(permit) && request.equals(test),
                new BoundedSkillExecutor.ControlPolicy() {
                    @Override public boolean mayInspect(TrustedContext caller, TrustedContext owner,
                                                        UUID run) { return owner.equals(caller); }
                    @Override public boolean mayCancel(TrustedContext caller, TrustedContext owner,
                                                       UUID run) { return owner.equals(caller); }
                }, fake, ignored -> { }, clock, ticks::get,
                new BoundedSkillExecutor.Settings(16, 16, 8, 64));
        Budgets.ExecutionLimits envelope = new Budgets.ExecutionLimits(limits.total(),
                limits.trial().actionDeadlineMillis());
        BoundedSkillExecutor.Start started = executor.startTrial(test, ref,
                new RunCorrelation(UUID.randomUUID(), ref, UUID.randomUUID()),
                envelope, usage, permit);
        if (started instanceof BoundedSkillExecutor.Rejected rejected) return rejected.reason();
        BoundedSkillExecutor.Run run = ((BoundedSkillExecutor.Started)started).run();
        for (int step = 0; step < 512; step++) {
            if (cancelled.getAsBoolean()) {
                run.cancel(test.context());
                return Reason.CANCELLED;
            }
            BoundedSkillExecutor.Progress progress = run.tick(test.context());
            if (progress.phase() == BoundedSkillExecutor.Phase.TERMINAL)
                return progress.summary().outcome().status() == ExecutionStatus.SUCCEEDED
                        ? null : progress.summary().outcome().reason() == Reason.BUDGET_EXHAUSTED
                        ? Reason.BUDGET_EXHAUSTED : Reason.ARTIFACT_INVALID;
            ticks.incrementAndGet();
        }
        run.cancel(test.context());
        return Reason.BUDGET_EXHAUSTED;
    }

    private static ValidatedRequest variant(ValidatedRequest original, int amount, boolean change) {
        Map<String, Value> args = new HashMap<>(original.request().arguments());
        args.put("amount", new IntValue(amount));
        if (change && Procedure.is(original.request().capability())) {
            var store = args.put("destination", args.get("other"));
            args.put("other", store);
        } else if (change) {
            if(args.get("source") instanceof ContainerValue c) {
                var box=c.value();args.put("source",new ContainerValue(new ContainerRef(box.dimension(),box.x()+1,box.y(),box.z())));
            } else {
            Cuboid source = ((AreaValue)args.get("source")).value();
            int dx = source.maxX() == Integer.MAX_VALUE ? -1 : 1;
            args.put("source", new AreaValue(new Cuboid(source.dimension(), source.minX() + dx,
                    source.minY(), source.minZ(), source.maxX() + dx, source.maxY(), source.maxZ())));
            }
            if(args.get("table") instanceof FacilityValue f) {var t=f.value();args.put("table",new FacilityValue(new FacilityRef(t.dimension(),t.x()==Integer.MAX_VALUE ? t.x()-1 : t.x()+1,t.y(),t.z())));}
            if(args.get("target") instanceof FacilityValue f){var t=f.value();args.put("target",new FacilityValue(new FacilityRef(t.dimension(),t.x()+1,t.y(),t.z())));}
            if(args.get("destination") instanceof ContainerValue destination) {
            ContainerRef target = destination.value();
            int tx = target.x() == Integer.MAX_VALUE ? -1 : 1;
            args.put("destination", new ContainerValue(new ContainerRef(target.dimension(),
                    target.x() + tx, target.y(), target.z())));
            }
        }
        if (InstalledCraft.ID.equals(original.request().capability())) {
            var order=InstalledCraft.order(original.request());
            args.put("batches",new IntValue(order.quantities(amount).batches()));
            var source=((ContainerValue)args.get("source")).value();
            if (!order.table()) args.put("worksite",new FacilityValue(new FacilityRef(source.dimension(),source.x(),source.y(),source.z())));
        }
        return new ValidatedRequest(new CapabilityRequest(original.request().capability(), args),
                original.context(), original.observation());
    }

    /** Explicit isolated simulation; only the subsequent native trial proves world placement. */
    private static final class FakePlacement implements GatewayPort {
        private record Action(RunCorrelation run,Operation operation,Map<String,Value> arguments) { }
        final ValidatedRequest bound;final Budgets.Ledger usage;final Map<ActionHandle,Action> pending=new HashMap<>();
        int next;UUID batch;String custody=RecipeTransaction.fingerprint("placement-fixture:0");
        FakePlacement(ValidatedRequest bound,Budgets.Ledger usage){this.bound=bound;this.usage=usage;}
        public ActionHandle start(ValidatedRequest request,RunCorrelation run,PrimitiveRequirement p,Map<String,Value> args,Budgets.Ledger ignored){
            var h=new ActionHandle(UUID.randomUUID(),run.runId());pending.put(h,new Action(run,GatewayPrimitives.instance().operation(p).orElse(null),Map.copyOf(args)));return h;
        }
        public ActionReceipt poll(ActionHandle h){
            var a=pending.remove(h);if(a==null || next>=5 || a.operation()!=CraftingTablePlacement.operations().get(next))return fail(h,Reason.REQUEST_INVALID);
            for(var entry:a.arguments().entrySet())if(!Objects.equals(bound.request().arguments().get(entry.getKey()),entry.getValue()))return fail(h,Reason.REQUEST_INVALID);
            var op=a.operation();next++;
            if(op==Operation.OBSERVE_TABLE_SITE || op==Operation.MOVE_TO_INPUT || op==Operation.MOVE_TO_PLACEMENT)
                return new ActionReceipt(h,true,0,List.of(),null,new BoolValue(true),null);
            usage.debit(Kind.ATTEMPTED_EFFECTS,1);usage.debit(Kind.COMMITTED_EFFECTS,1);
            var source=((ContainerValue)bound.request().arguments().get("source")).value();String before=custody;
            custody=RecipeTransaction.fingerprint("placement-fixture:"+next);
            boolean placed=op==Operation.PLACE_CRAFTING_TABLE;if(!placed)batch=UUID.randomUUID();
            var evidence=new PlacementTransaction.Evidence(CraftingTablePlacement.target(bound.request()),"fixture-source",RecipeTransaction.fingerprint("fixture-site"),before,custody,
                    placed?"minecraft:crafting_table":"minecraft:air",placed?"fixture-table":"");
            var receipt=new ResourceDelivery.Receipt(UUID.randomUUID(),bound.context(),a.run().runId(),h.id(),batch,
                    ((ActorValue)bound.request().arguments().get("actor")).value(),ResourceLeases.point(source),CraftingTablePlacement.address(bound.request()),ResourceDelivery.CRAFTING_TABLE,
                    placed?ResourceDelivery.Stage.PLACE:ResourceDelivery.Stage.WITHDRAW,1,new ResourceDelivery.BlockPosition(source.dimension(),source.x(),source.y(),source.z()),List.of(),null,evidence);
            return new ActionReceipt(h,true,1,List.of(),null,new IntValue(1),null,List.of(receipt));
        }
        ActionReceipt fail(ActionHandle h,Reason reason){return new ActionReceipt(h,true,0,List.of(),reason);}
        public ActionReceipt cancel(ActionHandle h){pending.remove(h);return fail(h,Reason.CANCELLED);}
    }

    /** Simulate only the isolated evidence gate. A consumed intermediate must actually have been output. */
    static final class FakeProcedure implements Procedure.Gateway {
        private final ValidatedRequest root;
        private FakePlanks active;
        private Procedure.Handoff transfer;
        FakeProcedure(ValidatedRequest root) { this.root = root; }
        public boolean released(UUID run) { return active != null && active.delivered == active.amount(); }
        public ActionHandle startChild(ValidatedRequest child, RunCorrelation pin, PrimitiveRequirement primitive,
                                       Map<String, Value> args, Budgets.Ledger usage, Procedure.Handoff handoff) {
            if (transfer != null && transfer != handoff) throw new IllegalStateException();
            transfer = handoff;
            var input = handoff.input();
            if (!child.equals(Procedure.child(root, pin.artifact().capability()))) throw new IllegalArgumentException();
            if (active == null || !active.bound.equals(child)) {
                var next = new FakePlanks(child, usage);
                next.sourceIdentity = child.request().arguments().get("source").toString();
                next.destinationIdentity = child.request().arguments().get("destination").toString();
                if (active == null) {
                    if (input != null || !child.request().arguments().get("source").equals(root.request().arguments().get("source")))
                        throw new IllegalArgumentException();
                } else {
                    if (input == null || !transfer.current() || !released(pin.runId()) || !input.item().equals(next.definition.input())
                            || !input.destination().equals(((ContainerValue)child.request().arguments().get("source")).value()))
                        throw new IllegalArgumentException();
                    next.stock = active.delivered;
                    next.custody = active.custody;
                    next.sequence = active.sequence;
                }
                active = next;
            }
            return active.start(child, pin, primitive, args, usage);
        }
        public ActionHandle start(ValidatedRequest request, RunCorrelation run, PrimitiveRequirement primitive,
                                  Map<String, Value> args, Budgets.Ledger usage) { throw new IllegalArgumentException(); }
        public ActionReceipt poll(ActionHandle handle) {
            var result = active.poll(handle);
            for (var row : result.resourceReceipts())
                if (transfer.input() == null && row.stage() == ResourceDelivery.Stage.DEPOSIT) {
                    var producer = active;
                    transfer.capture(row, () -> producer.delivered == row.quantity());
                }
            return result;
        }
        public ActionReceipt cancel(ActionHandle handle) { return active.cancel(handle); }
    }

    /** Explicit fake fixture only; passing this data simulation never proves Minecraft crafting. */
    private static final class FakePlanks implements GatewayPort {
        String sourceIdentity = "fake-source", destinationIdentity = "fake-target";
        final ValidatedRequest bound;final Budgets.Ledger usage;
        final Map<ActionHandle,Map.Entry<RunCorrelation,Map.Entry<Operation,Map<String,Value>>>> pending=new HashMap<>();
        boolean prepared,inputHeld;int position,stock,outputs,delivered,sequence;UUID batch;
        final RecipeTransaction.Snapshot recipe;
        final RecipeProduction.Definition definition;
        String custody=RecipeTransaction.fingerprint("fake-custody:0");
        FakePlanks(ValidatedRequest bound,Budgets.Ledger usage) {this.bound=bound;this.usage=usage;
            definition=RecipeProduction.of(bound.request().capability());stock=definition.inputs(amount());
            recipe=new RecipeTransaction.Snapshot(definition.recipe(),RecipeTransaction.fingerprint("fake-static-recipe"),1,definition.totalInputs(),definition.outputPerBatch(),0);}
        int amount() {return Math.toIntExact(((IntValue)bound.request().arguments().get("amount")).value());}
        public ActionHandle start(ValidatedRequest request,RunCorrelation run,PrimitiveRequirement primitive,Map<String,Value> args,Budgets.Ledger ignored) {
            var handle=new ActionHandle(UUID.randomUUID(),run.runId());var op=GatewayPrimitives.instance().operation(primitive).orElse(null);
            if(op!=null)pending.put(handle,Map.entry(run,Map.entry(op,Map.copyOf(args))));return handle;
        }
        public ActionReceipt poll(ActionHandle handle) {
            var action=pending.remove(handle);
            if(action==null)return fail(handle,Reason.UNSUPPORTED_PRIMITIVE);
            var op=action.getValue().getKey();
            if(!RecipeProduction.permits(bound.request().capability(),op))return fail(handle,Reason.REQUEST_INVALID);
            op=op.shared();var args=action.getValue().getValue();
            if(!bound.request().arguments().get("actor").equals(args.get("actor"))
                    || args.containsKey("source") && !bound.request().arguments().get("source").equals(args.get("source"))
                    || args.containsKey("destination") && !bound.request().arguments().get("destination").equals(args.get("destination")))
                return fail(handle,Reason.REQUEST_INVALID);
            if(op==Operation.OBSERVE_PLANK_INPUTS || op==Operation.OBSERVE_STICK_INPUTS || op==Operation.OBSERVE_AXE_INPUTS || op==Operation.OBSERVE_TABLE_INPUTS) {
                if(prepared || !new IntValue(amount()).equals(args.get("amount")))return fail(handle,Reason.REQUEST_INVALID);
                prepared=true;return new ActionReceipt(handle,true,0,List.of(),null,new BoolValue(true),null);
            }
            if(!prepared)return fail(handle,Reason.REQUEST_INVALID);
            if(op==Operation.MOVE_TO_INPUT || op==Operation.MOVE_TO_DESTINATION || op==Operation.MOVE_TO_TABLE) {
                position=op==Operation.MOVE_TO_INPUT ? 1 : op==Operation.MOVE_TO_TABLE ? 3 : 2;
                return new ActionReceipt(handle,true,0,List.of(),null,new BoolValue(true),null);
            }
            ResourceDelivery.Stage stage;int q,consumed=0,produced=0,retained=0;
            if(op==Operation.WITHDRAW_OAK_LOG || op==Operation.WITHDRAW_OAK_PLANKS || op==Operation.WITHDRAW_AXE_INPUTS || op==Operation.WITHDRAW_TABLE_PLANKS) {
                if(position!=1 || stock<definition.inputPerBatch() || inputHeld || outputs>0)return fail(handle,Reason.RESOURCE_MISSING);
                stock-=definition.inputPerBatch();inputHeld=true;batch=UUID.randomUUID();stage=ResourceDelivery.Stage.WITHDRAW;q=definition.inputPerBatch();
            } else if(op==Operation.CRAFT_OAK_PLANKS || op==Operation.CRAFT_STICKS || op==Operation.CRAFT_WOODEN_AXE || op==Operation.CRAFT_CRAFTING_TABLE) {
                if(!inputHeld || position!=(definition.axe() ? 3 : 1))return fail(handle,Reason.RESOURCE_MISSING);
                inputHeld=false;outputs=definition.outputPerBatch();q=outputs;consumed=definition.totalInputs();produced=outputs;retained=outputs;stage=ResourceDelivery.Stage.CRAFT;
            } else if(op==Operation.TRANSFER_OAK_PLANKS || op==Operation.TRANSFER_STICKS || op==Operation.TRANSFER_WOODEN_AXES || op==Operation.TRANSFER_CRAFTING_TABLES) {
                if(position!=2 || outputs<1 || delivered>=amount() || !new IntValue(amount()).equals(args.get("amount")))return fail(handle,Reason.REQUEST_INVALID);
                q=Math.min(outputs,amount()-delivered);outputs-=q;delivered+=q;retained=outputs;stage=ResourceDelivery.Stage.DEPOSIT;
            } else return fail(handle,Reason.UNSUPPORTED_PRIMITIVE);
            usage.debit(Kind.ATTEMPTED_EFFECTS,1);usage.debit(Kind.COMMITTED_EFFECTS,1);
            String before=custody;custody=RecipeTransaction.fingerprint("fake-custody:"+(++sequence));
            var a=bound.request().arguments();var source=((ContainerValue)a.get("source")).value();
            var t=new RecipeTransaction.Transformation(recipe,consumed,produced,0,retained,before,custody,sourceIdentity,destinationIdentity,definition.axe() ? ((FacilityValue)bound.request().arguments().get("table")).value() : null,definition.axe() ? "fake-table" : "");
            var receipt=new ResourceDelivery.Receipt(UUID.randomUUID(),bound.context(),action.getKey().runId(),handle.id(),batch,
                    ((ActorValue)a.get("actor")).value(),ResourceLeases.point(source),((ContainerValue)a.get("destination")).value(),
                    stage==ResourceDelivery.Stage.WITHDRAW ? definition.input() : definition.output(),stage,q,
                    new ResourceDelivery.BlockPosition(source.dimension(),source.x(),source.y(),source.z()),List.of(),t);
            var rows=new ArrayList<ResourceDelivery.Receipt>();rows.add(receipt);
            if(definition.axe() && stage==ResourceDelivery.Stage.WITHDRAW)rows.add(new ResourceDelivery.Receipt(UUID.randomUUID(),bound.context(),action.getKey().runId(),
                    UUID.nameUUIDFromBytes((handle.id()+":sticks").getBytes(java.nio.charset.StandardCharsets.UTF_8)),batch,receipt.actor(),receipt.source(),receipt.destination(),
                    ResourceDelivery.STICK,stage,2,receipt.sourceBlock(),List.of(),t));
            return new ActionReceipt(handle,true,1,List.of(),null,new IntValue(q),null,rows);
        }
        ActionReceipt fail(ActionHandle h,Reason r) {return new ActionReceipt(h,true,0,List.of(),r);}
        public ActionReceipt cancel(ActionHandle h) {pending.remove(h);return fail(h,Reason.CANCELLED);}
    }
    private static String sha256(String value) {
        try {
            return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(
                    value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) { throw new AssertionError(impossible); }
    }

    static final class FakeCrops implements GatewayPort {
        private record Drop(UUID batch, int count) { }
        private record Action(ActionHandle handle, RunCorrelation run, Operation operation,
                              Map<String, Value> arguments) { }
        private final ValidatedRequest bound;
        private final Budgets.Ledger usage;
        private final Map<ActionHandle, Action> pending = new HashMap<>();
        private final ArrayDeque<Drop> ground = new ArrayDeque<>();
        private final ArrayDeque<Drop> carried = new ArrayDeque<>();
        private int standing;
        private long delivered;
        FakeCrops(ValidatedRequest bound, Budgets.Ledger usage) {
            this.bound = bound; this.usage = usage;
            standing = Math.toIntExact(((IntValue)bound.request().arguments().get("amount")).value());
        }
        @Override public ActionHandle start(ValidatedRequest request, RunCorrelation run,
                PrimitiveRequirement primitive, Map<String, Value> arguments, Budgets.Ledger ignored) {
            ActionHandle handle = new ActionHandle(UUID.randomUUID(), run.runId());
            Operation operation = GatewayPrimitives.instance().operation(primitive).orElse(null);
            pending.put(handle, new Action(handle, run, operation, Map.copyOf(arguments)));
            return handle;
        }
        @Override public ActionReceipt poll(ActionHandle handle) {
            Action action = pending.remove(handle);
            if (action == null || action.operation() == null)
                return receipt(handle, Reason.UNSUPPORTED_PRIMITIVE);
            Map<String, Value> args = action.arguments();
            if(oak() ? !LogAcquisition.permits(bound.request().capability(),action.operation()) : action.operation().boundLog() || action.operation().birchLog() || action.operation().birchPlank() || action.operation().oak())
                return receipt(handle,Reason.REQUEST_INVALID);
            if (!bound.request().arguments().get("actor").equals(args.get("actor")))
                return receipt(handle, Reason.AUTHORITY_DENIED);
            try {
                return switch (action.operation().shared()) {
                    case OBSERVE_BIRCH_SOURCE, OBSERVE_SOURCE, OBSERVE_OAK_SOURCE -> {
                        usage.debit(Kind.OBSERVATIONS, 1);
                        if (!bound.request().arguments().get("source").equals(args.get("source")))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        yield observed(handle, standing, "source");
                    }
                    case OBSERVE_LOG_INVENTORY, OBSERVE_BIRCH_INVENTORY, OBSERVE_INVENTORY, OBSERVE_OAK_INVENTORY -> {
                        usage.debit(Kind.OBSERVATIONS, 1);
                        yield observed(handle, carried.stream().mapToInt(Drop::count).sum(), "inventory");
                    }
                    case OBSERVE_BIRCH_CONTAINER, OBSERVE_CONTAINER, OBSERVE_OAK_CONTAINER -> {
                        usage.debit(Kind.OBSERVATIONS, 1);
                        if (!bound.request().arguments().get("destination").equals(args.get("destination")))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        yield observed(handle, delivered, "container");
                    }
                    case HARVEST_NEXT_LOG, HARVEST_NEXT_BIRCH_LOG, HARVEST_NEXT_WHEAT, HARVEST_WHEAT, HARVEST_NEXT_OAK_LOG -> {
                        if ((action.operation() == Operation.HARVEST_NEXT_WHEAT || action.operation().shared()==Operation.HARVEST_NEXT_OAK_LOG)
                                ? !bound.request().arguments().get("source").equals(args.get("source"))
                                : !atSource(args)) yield receipt(handle, Reason.TARGET_INVALID);
                        if (standing == 0) yield receipt(handle, Reason.RESOURCE_MISSING);
                        usage.debit(Kind.ATTEMPTED_EFFECTS, 1);
                        usage.debit(Kind.COMMITTED_EFFECTS, 1);
                        standing--;
                        Drop drop = new Drop(UUID.randomUUID(), 1);
                        ground.add(drop);
                        yield effect(action, drop, CropDelivery.Stage.HARVEST, 1);
                    }
                    case PICKUP_TRACKED_LOGS, PICKUP_TRACKED_BIRCH_LOGS, PICKUP_TRACKED_WHEAT, PICKUP_WHEAT, PICKUP_TRACKED_OAK_LOGS -> {
                        if (action.operation() == Operation.PICKUP_WHEAT && !atSource(args))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        if (ground.isEmpty()) yield receipt(handle, Reason.RESOURCE_MISSING);
                        usage.debit(Kind.ATTEMPTED_EFFECTS, 1);
                        usage.debit(Kind.COMMITTED_EFFECTS, 1);
                        Drop drop = ground.remove();
                        carried.add(drop);
                        yield effect(action, drop, CropDelivery.Stage.PICKUP, drop.count());
                    }
                    case TRANSFER_LOGS, TRANSFER_BIRCH_LOGS, TRANSFER_WHEAT, TRANSFER_OAK_LOGS -> {
                        if (!bound.request().arguments().get("destination").equals(args.get("destination")))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        long requested = ((IntValue)args.get("amount")).value();
                        long available = carried.stream().mapToLong(Drop::count).sum();
                        if (requested > available) yield receipt(handle, Reason.RESOURCE_MISSING);
                        usage.debit(Kind.ATTEMPTED_EFFECTS, 1);
                        usage.debit(Kind.COMMITTED_EFFECTS, 1);
                        List<CropDelivery.CropReceipt> records = new ArrayList<>();
                        List<ResourceDelivery.Receipt> resources=new ArrayList<>();
                        long left = requested;
                        while (left > 0) {
                            Drop drop = carried.remove();
                            int count = (int)Math.min(left, drop.count());
                            if(oak()) resources.add(resource(action,drop.batch(),CropDelivery.Stage.DEPOSIT,count));
                            else records.add(crop(action, drop.batch(), CropDelivery.Stage.DEPOSIT, count));
                            if (count < drop.count())
                                carried.addFirst(new Drop(drop.batch(), drop.count() - count));
                            left -= count;
                        }
                        delivered += requested;
                        yield new ActionReceipt(handle, true, 1, records, null,
                                new IntValue(requested), null,resources);
                    }
                    case OBSERVE_RECIPE,WITHDRAW_INGREDIENTS,MOVE_TO_WORKSITE,CRAFT_BATCH,TRANSFER_OUTPUT,OBSERVE_PLANK_VARIANT_INPUTS,WITHDRAW_PLANK_VARIANT_INPUT,CRAFT_PLANK_VARIANT,TRANSFER_PLANK_VARIANT,
                         OBSERVE_BIRCH_PLANK_INPUTS,WITHDRAW_BIRCH_LOG,CRAFT_BIRCH_PLANKS,TRANSFER_BIRCH_PLANKS,OBSERVE_TABLE_SITE,WITHDRAW_TABLE_ITEM,MOVE_TO_PLACEMENT,PLACE_CRAFTING_TABLE,OBSERVE_TABLE_INPUTS,WITHDRAW_TABLE_PLANKS,CRAFT_CRAFTING_TABLE,TRANSFER_CRAFTING_TABLES,OBSERVE_PLANK_INPUTS,OBSERVE_STICK_INPUTS,OBSERVE_AXE_INPUTS,MOVE_TO_TABLE,WITHDRAW_AXE_INPUTS,CRAFT_WOODEN_AXE,TRANSFER_WOODEN_AXES,MOVE_TO_INPUT,WITHDRAW_OAK_LOG,WITHDRAW_OAK_PLANKS,CRAFT_OAK_PLANKS,CRAFT_STICKS,TRANSFER_OAK_PLANKS,TRANSFER_STICKS -> receipt(handle,Reason.UNSUPPORTED_PRIMITIVE);
                    case APPROACH_LOG, APPROACH_BIRCH_LOG, MOVE, MOVE_TO_SOURCE, MOVE_TO_DESTINATION, APPROACH_OAK_LOG -> {
                        if ((action.operation() == Operation.MOVE_TO_SOURCE || action.operation().shared()==Operation.APPROACH_OAK_LOG)
                                && !bound.request().arguments().get("source").equals(args.get("source")))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        if (action.operation() == Operation.MOVE_TO_DESTINATION
                                && !bound.request().arguments().get("destination").equals(args.get("destination")))
                            yield receipt(handle, Reason.TARGET_INVALID);
                        usage.debit(Kind.TRAVEL_BLOCKS, 1);
                        yield new ActionReceipt(handle, true, 0, List.of(), null,
                                new BoolValue(true), null);
                    }
                };
            } catch (Budgets.Exhausted exhausted) { return receipt(handle, Reason.BUDGET_EXHAUSTED); }
        }
        private boolean atSource(Map<String, Value> args) {
            Cuboid area = ((AreaValue)bound.request().arguments().get("source")).value();
            long x = ((IntValue)args.get("x")).value(), y = ((IntValue)args.get("y")).value();
            long z = ((IntValue)args.get("z")).value();
            return x >= area.minX() && x <= area.maxX() && y >= area.minY()
                    && y <= area.maxY() && z >= area.minZ() && z <= area.maxZ();
        }
        private ActionReceipt observed(ActionHandle handle, long count, String target) {
            return new ActionReceipt(handle, true, 0, List.of(), null, new IntValue(count),
                    new ObservationSnapshot(bound.observation(), count > 0
                            ? ObservationStatus.PRESENT : ObservationStatus.ABSENT,
                            target, 0, 1, Map.of(oak() ? LogAcquisition.count(bound.request().capability()) : "wheat", count)));
        }
        private ActionReceipt effect(Action action, Drop drop, CropDelivery.Stage stage, int count) {
            if(oak()) return new ActionReceipt(action.handle(),true,1,List.of(),null,new IntValue(count),null,
                    List.of(resource(action,drop.batch(),stage,count)));
            return new ActionReceipt(action.handle(), true, 1,
                    List.of(crop(action, drop.batch(), stage, count)), null, new IntValue(count), null);
        }
        private boolean oak() { return LogAcquisition.is(bound.request().capability()); }
        private ResourceDelivery.Receipt resource(Action action,UUID batch,CropDelivery.Stage stage,int count) {
            var a=bound.request().arguments(); var source=((AreaValue)a.get("source")).value();
            return new ResourceDelivery.Receipt(UUID.randomUUID(),bound.context(),action.run().runId(),action.handle().id(),batch,
                    ((ActorValue)a.get("actor")).value(),source,((ContainerValue)a.get("destination")).value(),LogAcquisition.item(bound.request()),
                    ResourceDelivery.Stage.valueOf(stage.name()),count,
                    new ResourceDelivery.BlockPosition(source.dimension(),source.minX(),source.minY(),source.minZ()),List.of(batch));
        }
        private CropDelivery.CropReceipt crop(Action action, UUID batch, CropDelivery.Stage stage,
                                              int count) {
            return new CropDelivery.CropReceipt(UUID.randomUUID(), action.run().runId(), batch,
                    ((ActorValue)bound.request().arguments().get("actor")).value(),
                    ((AreaValue)bound.request().arguments().get("source")).value(),
                    ((ContainerValue)bound.request().arguments().get("destination")).value(),
                    stage, count);
        }
        private ActionReceipt receipt(ActionHandle handle, Reason reason) {
            return new ActionReceipt(handle, true, 0, List.of(), reason);
        }
        @Override public ActionReceipt cancel(ActionHandle handle) {
            pending.remove(handle);
            return receipt(handle, Reason.CANCELLED);
        }
    }
}
