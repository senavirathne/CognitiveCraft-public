package dev.aivillages.core.kernel;

import java.nio.charset.StandardCharsets;
import java.util.*;
import org.junit.jupiter.api.Test;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.OakPlankTestSupport.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static dev.aivillages.core.kernel.VersionedSkillRepository.*;
import static org.junit.jupiter.api.Assertions.*;

final class ProcedureTest {
    static final ContainerRef RELAY = new ContainerRef(ACTOR.dimension(), 2, 0, 1);
    private final ValidatedRequest bound = new ValidatedRequest(
            Procedure.request(ACTOR, SOURCE, "stick", TARGET, "oak_planks", RELAY),
            OWNER, JobLifecycleStoreTest.observation());
    private final Catalog catalog = new Catalog();
    private final SkillCompiler compiler = new SkillCompiler(PlanningGoals.catalog(), GatewayPrimitives.instance(),
            catalog::descriptor);
    private final ArtifactRef supply = admit(OakPlankTestSupport.program());
    private final ArtifactRef consume = admit(StickTestSupport.program());
    private final CapabilityResolver.Engine resolver = new CapabilityResolver.Engine(PlanningGoals.catalog(),
            GatewayPrimitives.instance(), catalog, null, PlanningGoals.support(), (a,c) -> true,
            (a,r,c) -> !catalog.hidden.contains(r), (a,e,c) -> true, CapabilityResolver.cropPrerequisites(),
            () -> 1, CapabilityResolver.Limits.defaults());

    private static final class Catalog implements CapabilityResolver.CandidateSource, BoundedSkillExecutor.ArtifactSource {
        final Map<ArtifactRef, SkillArtifact> entries = new HashMap<>();
        final Set<ArtifactRef> hidden = new HashSet<>();
        final Set<ArtifactRef> incompatible = new HashSet<>();
        boolean incomplete;
        public long revision() { return entries.size(); }
        public Optional<SkillArtifact> body(ArtifactRef ref) { return Optional.ofNullable(entries.get(ref)); }
        public Optional<ArtifactDescriptor> descriptor(ArtifactRef ref) { return body(ref).map(SkillArtifact::descriptor); }
        public Optional<AdmissionRecord> admission(ArtifactRef ref) {
            return body(ref).map(a -> new AdmissionRecord(ref, AdmissionStatus.ADMITTED,
                    new EvidenceRef("fixture", "fixture", "fixture"), null, revision()));
        }
        public Optional<Compatibility> compatibility(ArtifactRef ref) {
            return body(ref).map(a -> incompatible.contains(ref)
                    ? new Compatibility(ref, CompatibilityStatus.INCOMPATIBLE, List.of(Reason.DEPENDENCY_INCOMPATIBLE), "v2")
                    : new Compatibility(ref, CompatibilityStatus.COMPATIBLE, List.of(), "v1"));
        }
        public Page page(CapabilityId id, String after, int size) {
            if (incomplete && !Procedure.is(id)) return new Page(List.of(), "", false, revision());
            var list = entries.keySet().stream().filter(r -> r.capability().equals(id))
                    .sorted(Comparator.comparing(ArtifactRef::sha256)).map(r -> new Candidate(r, AdmissionStatus.ADMITTED,
                            compatibility(r).orElseThrow(), Integrity.VERIFIED)).toList();
            return new Page(list, "", true, revision());
        }
    }

    private ObservationSnapshot observed() {
        var id = UUID.nameUUIDFromBytes(ResourceLeases.point(SOURCE).toString().getBytes(StandardCharsets.UTF_8));
        return new ObservationSnapshot(bound.observation(), ObservationStatus.PRESENT, "source:" + id, 1, 1,
                Map.of("ready_roles", 2L, "unknown_cells", 0L));
    }
    private ArtifactRef admit(String program) {
        var skill = assertInstanceOf(SkillCompiler.Success.class, compiler.compile(program)).skill();
        var ref = skill.artifact().descriptor().ref();
        catalog.entries.put(ref, skill.artifact());
        return ref;
    }
    private Map<String,Object> call(ArtifactRef ref, String from, String to) {
        return Map.of("op", "call", "kind", "skill", "ref", JobCodec.ref(ref), "args",
                Map.of("actor", Map.of("param","actor"), "amount", Map.of("int",RecipeProduction.of(ref.capability()).outputPerBatch()),
                        "source", Map.of("param",from), "destination", Map.of("param",to)), "into", to + "Result");
    }
    private String program(boolean reverse, boolean bypass) {
        var first = call(supply, "source", "other");
        var second = call(consume, bypass ? "source" : "other", "destination");
        return StrictJson.canonical(Map.of("schema",1,"capability",bound.request().capability().name(),
                "capabilityVersion",1,"dependencies",List.of(JobCodec.ref(consume), JobCodec.ref(supply)),
                "body",List.of(reverse ? second : first, reverse ? first : second,
                        Map.of("op","result","value",Map.of("param","amount")))));
    }
    @Test void invalidContractsCannotAliasEndpointsOrClaimUnrelatedOutputs() {
        assertThrows(IllegalArgumentException.class, () -> Procedure.request(ACTOR, SOURCE, "stick", SOURCE, "oak_planks", RELAY));
        assertThrows(IllegalArgumentException.class, () -> Procedure.request(ACTOR, SOURCE, "stick", TARGET, "stick", RELAY));
        assertThrows(IllegalArgumentException.class, () -> Procedure.request(ACTOR, SOURCE, "stick", TARGET, "java.lang.Runtime", RELAY));
        assertTrue(Procedure.valid(bound.request()));
        assertEquals(bound.request(), assertInstanceOf(RequestCodec.Valid.class,
                RequestCodec.decodeStored(RequestCodec.encode(bound.request()))).request());
    }
    @Test void reversingTheRequestedRolesReusesTheSameBodyWithTheCorrectDestinations() {
        var parent = admit(program(false, false));
        var swapped = Procedure.request(ACTOR, SOURCE, "oak_planks", RELAY, "stick", TARGET);
        assertEquals(bound.request(), swapped);
        var changed = Procedure.request(ACTOR, SOURCE, "oak_planks", TARGET, "stick", RELAY);
        assertNotEquals(bound.request(), changed);
        var fresh = new ValidatedRequest(changed, OWNER, bound.observation());
        assertEquals(parent, resolver.resolve(fresh, observed()).routing().artifact());
        assertEquals(new ContainerValue(TARGET), Procedure.child(fresh, supply.capability()).request().arguments().get("destination"));
        assertEquals(new ContainerValue(TARGET), Procedure.child(fresh, consume.capability()).request().arguments().get("source"));
        assertEquals(new ContainerValue(RELAY), Procedure.child(fresh, consume.capability()).request().arguments().get("destination"));
    }
    @Test void materialFlowAndYieldDoNotDependOnWhichRoleSortsFirst() {
        var end = admit(TableTestSupport.program());
        var goal = Procedure.request(ACTOR, SOURCE, "crafting_table", TARGET, "oak_planks", RELAY);
        var request = new ValidatedRequest(goal, OWNER, bound.observation());
        assertEquals(new IntValue(1), Procedure.child(request, end.capability()).request().arguments().get("amount"));
        var input = StrictJson.canonical(Map.of("schema",1,"capability",goal.capability().name(),
                "capabilityVersion",1,"dependencies",List.of(JobCodec.ref(end), JobCodec.ref(supply)),
                "body",List.of(call(supply,"source","destination"), call(end,"destination","other"),
                        Map.of("op","result","value",Map.of("param","amount")))));
        var skill = assertInstanceOf(SkillCompiler.Success.class, compiler.compile(input)).skill();
        var runner = new CropFixtureRunner(catalog, PlanningGoals.catalog(), GatewayPrimitives.instance(),
                (a,r,c) -> !catalog.hidden.contains(r), Runnable::run, CLOCK);
        var limits = envelope();
        var usage = new Budgets.Ledger(limits.total(), CLOCK);
        var result = runner.evaluate(skill, request, limits, usage, () -> false).toCompletableFuture().join();
        assertTrue(result.passed(), result.toString());
        assertEquals(2, result.cases());
        assertEquals(12L, usage.snapshot().get(Budgets.Kind.COMMITTED_EFFECTS));
    }

    @Test void compilerChecksOrderCoverageAndExactArgumentsAtLoad() {
        var compiled = assertInstanceOf(SkillCompiler.Success.class, compiler.compile(program(false, false))).skill();
        assertEquals(Set.of(supply, consume), Set.copyOf(compiled.program().dependencies()));
        assertEquals(compiled, assertInstanceOf(SkillCompiler.Success.class, compiler.compile(compiled.artifact().canonicalIr())).skill());
        for (var invalid : List.of(program(true,false), program(false,true),
                program(false,false).replace(supply.sha256(), "b".repeat(64)),
                program(false,false).replace("\"param\":\"destination\"", "\"param\":\"other\""),
                program(false,false).replace("\"int\":4", "\"int\":1")))
            assertInstanceOf(SkillCompiler.Failure.class, compiler.compile(invalid));
    }
    @Test void onlyCompleteEligibleLeavesCanStartResearch() {
        var before = resolver.resolve(bound, observed());
        assertEquals(ResolutionStatus.MISSING_IMPLEMENTATION, before.routing().status());
        assertEquals(Set.of(consume, supply), new HashSet<>(resolver.procedureChoices(bound, observed(),
                before.catalogRevision()).methods().stream().map(ArtifactDescriptor::ref).toList()));
        catalog.hidden.add(consume);
        var denied = resolver.resolve(bound, observed());
        assertEquals(ResolutionStatus.BLOCKED, denied.routing().status());
        assertEquals(Reason.KNOWLEDGE_REQUIRED, denied.routing().reason());
        assertFalse(denied.toString().contains(consume.sha256()));
        assertTrue(resolver.procedureChoices(bound, observed(), catalog.revision()).methods().isEmpty());
        catalog.hidden.clear();
        catalog.incomplete = true;
        assertFalse(resolver.resolve(bound, observed()).complete());
        catalog.incomplete = false;
        catalog.incompatible.add(supply);
        assertEquals(ResolutionStatus.INCOMPATIBLE, resolver.resolve(bound, observed()).routing().status());
        catalog.incompatible.clear();
        var parent = admit(program(false,false));
        assertEquals(parent, resolver.resolve(bound, observed()).routing().artifact());
        catalog.hidden.add(supply);
        assertEquals(ResolutionStatus.BLOCKED, resolver.resolve(bound, observed()).routing().status());
    }
    private Budgets.ResearchLimits envelope() {
        var execution = OakPlankProduction.executionLimits(CLOCK.millis());
        var total = new EnumMap<Budgets.Kind,Long>(execution.total().maxima());
        // Match the server's existing research envelope, including the two isolated fixtures.
        total.put(Budgets.Kind.CALLS, 512L);
        total.put(Budgets.Kind.ATTEMPTED_EFFECTS, 300L);
        total.put(Budgets.Kind.COMMITTED_EFFECTS, 300L);
        total.put(Budgets.Kind.INPUT_BYTES, 8192L);
        total.put(Budgets.Kind.OUTPUT_BYTES, 8192L);
        total.put(Budgets.Kind.CANDIDATES, 1L);
        total.put(Budgets.Kind.TRIALS, 1L);
        var base = new Budgets.ResearchLimits(new Budgets.InferenceLimits(new Budgets.Limits(Map.of(
                Budgets.Kind.CALLS,1L, Budgets.Kind.INPUT_BYTES,8192L, Budgets.Kind.OUTPUT_BYTES,8192L),
                execution.total().deadlineEpochMillis()), 8192, 8192), execution, new Budgets.Limits(total,execution.total().deadlineEpochMillis()));
        return OakPlankProduction.researchLimits(CLOCK.millis(), base);
    }
    @Test void isolatedExecutorRequiresBothTransfersInBothBindingSets() {
        var skill = assertInstanceOf(SkillCompiler.Success.class, compiler.compile(program(false,false))).skill();
        var runner = new CropFixtureRunner(catalog, PlanningGoals.catalog(), GatewayPrimitives.instance(),
                (a,r,c) -> !catalog.hidden.contains(r), Runnable::run, CLOCK);
        var envelope = envelope();
        var usage = new Budgets.Ledger(envelope.total(), CLOCK);
        var evidence = runner.evaluate(skill,bound,envelope,usage,()->false).toCompletableFuture().join();
        assertTrue(evidence.passed(), evidence.toString());
        assertEquals(2, evidence.cases());
        assertEquals(12L, usage.snapshot().get(Budgets.Kind.COMMITTED_EFFECTS));
        catalog.hidden.add(consume);
        var failed = runner.evaluate(skill,bound,envelope,usage,()->false).toCompletableFuture().join();
        assertFalse(failed.passed());
        assertEquals(12L, usage.snapshot().get(Budgets.Kind.COMMITTED_EFFECTS));
    }

    private final JobLifecycleStoreTest.Memory memory = new JobLifecycleStoreTest.Memory(OWNER.scope().worldId());
    JobLifecycleStore reopen() {
        return new JobLifecycleStore(memory.state, memory,
                JobLifecycleStore.privateJobs((actor, caller) -> ACTOR.equals(actor) && OWNER.equals(caller)),
                c -> {}, PlanningGoals.catalog(), JobLifecycleStoreTest.environment(), CLOCK, Jobs.Settings.defaults(), false);
    }
    BoundedSkillExecutor.ArtifactSource artifacts() { return catalog; }
    Jobs.Job assign(JobLifecycleStore jobs) {
        var id = UUID.randomUUID();
        var allowance = OakPlankProduction.executionLimits(CLOCK.millis()).total();
        var created = jobs.create(id, id, bound.request(), OWNER, bound.observation(), allowance, List.of());
        assertTrue(created.accepted(), created.toString());
        jobs.tick();
        var job = jobs.query(id, OWNER);
        var parent = admit(program(false,false));
        var assigned = jobs.assign(id, job.guard(), UUID.randomUUID(), ACTOR, parent,
                List.of(parent, supply, consume), allowance, OWNER);
        assertTrue(assigned.accepted(), assigned.toString());
        jobs.tick();
        return jobs.query(id, OWNER);
    }
    private List<ResourceDelivery.Receipt> effects(UUID run) {
        var rows = new ArrayList<ResourceDelivery.Receipt>();
        for (var method : List.of(supply, consume)) {
            var leaf = Procedure.child(bound, method.capability());
            var source = ((ContainerValue) leaf.request().arguments().get("source")).value();
            var target = ((ContainerValue) leaf.request().arguments().get("destination")).value();
            var batch = UUID.randomUUID();
            var d = RecipeProduction.of(method.capability());
            var recipe = new RecipeTransaction.Snapshot(d.recipe(), RecipeTransaction.fingerprint(d.recipe()), 1,
                    d.inputPerBatch(), d.outputPerBatch(), 0);
            for (var stage : List.of(ResourceDelivery.Stage.WITHDRAW, ResourceDelivery.Stage.CRAFT, ResourceDelivery.Stage.DEPOSIT)) {
                boolean craft = stage == ResourceDelivery.Stage.CRAFT;
                boolean withdraw = stage == ResourceDelivery.Stage.WITHDRAW;
                var change = new RecipeTransaction.Transformation(recipe, craft ? recipe.inputs() : 0,
                        craft ? recipe.outputs() : 0, 0, craft ? recipe.outputs() : 0,
                        RecipeTransaction.fingerprint("actor/" + rows.size()),
                        RecipeTransaction.fingerprint("actor/" + (rows.size() + 1)), source.toString(), target.toString());
                rows.add(new ResourceDelivery.Receipt(UUID.randomUUID(), OWNER, run, UUID.randomUUID(), batch, ACTOR,
                        ResourceLeases.point(source), target, withdraw ? d.input() : d.output(), stage,
                        withdraw ? recipe.inputs() : recipe.outputs(),
                        new ResourceDelivery.BlockPosition(source.dimension(), source.x(), source.y(), source.z()),
                        List.of(), change));
            }
        }
        return List.copyOf(rows);
    }
    private Jobs.Report report(Jobs.Job job, List<ResourceDelivery.Receipt> rows, boolean complete) {
        var a = job.current();
        long count = rows.size();
        return new Jobs.Report(a.id(), a.generation(), count, Map.of(Budgets.Kind.COMMITTED_EFFECTS, count), List.of(),
                complete ? new Execution(ExecutionStatus.SUCCEEDED, null, count,
                        new EvidenceRef(a.id().toString(), "bound-procedure:1", OWNER.scope().domainId().toString())) : null, rows);
    }

    @Test void leaseAuthorityIsConfinedToTheCurrentRunAndExactMethodAndEndpoint() {
        var jobs = reopen();
        var job = assign(jobs);
        var authority = new JobLeaseOwners(jobs, CLOCK);
        var id = job.current().id();
        var pin = new RunCorrelation(id, supply, null);
        var parent = job.current().executions().getFirst().artifact();
        assertThrows(IllegalArgumentException.class, () -> new Jobs.ExecutionReference(id, parent, List.of(parent, supply)));
        assertThrows(IllegalArgumentException.class, () -> new Jobs.ExecutionReference(id, parent, List.of(parent, supply,
                new ArtifactRef(supply.capability(), "c".repeat(64)))));
        assertFalse(jobs.pin(job.id(), job.guard(), new Jobs.ExecutionReference(UUID.randomUUID(), parent,
                List.of(parent, supply, consume)), OWNER).accepted());
        var child = Procedure.child(bound, supply.capability());
        assertEquals(job, authority.execution(child, pin));
        assertThrows(SecurityException.class, () -> authority.execution(child,
                new RunCorrelation(id, new ArtifactRef(supply.capability(), "b".repeat(64)), null)));
        assertThrows(SecurityException.class, () -> authority.execution(child, new RunCorrelation(UUID.randomUUID(), supply, null)));
        assertThrows(SecurityException.class, () -> authority.execution(OakPlankTestSupport.bound(4), pin));
        assertThrows(SecurityException.class, () -> authority.execution(Procedure.child(bound, consume.capability()), pin));
    }
    @Test void onlyTheMatchingTwoTransformationsSettleOnceAndSurviveReload() throws Exception {
        var jobs = reopen();
        var job = assign(jobs);
        var id = job.current().id();
        var rows = effects(id);
        assertEquals(2, Procedure.quantity(bound, id, rows));
        assertThrows(IllegalArgumentException.class, () -> Procedure.quantity(bound, UUID.randomUUID(), rows));
        assertThrows(IllegalArgumentException.class, () -> Procedure.quantity(bound, id, rows.subList(3,6)));
        assertThrows(IllegalArgumentException.class, () -> Procedure.quantity(bound, id, rows.reversed()));
        var multiple = new ArrayList<>(rows);
        multiple.set(5, rows.get(2));
        assertThrows(IllegalArgumentException.class, () -> Procedure.quantity(bound, id, multiple));
        for (int n = 0; n < 6; n++) {
            var prefix = rows.subList(0, n);
            assertEquals(n / 3, Procedure.quantity(bound, id, prefix));
            assertFalse(jobs.recordExecutionResult(job.id(), job.guard(), report(job, prefix, true), OWNER).accepted());
        }
        var done = report(job, rows, true);
        var changed = jobs.recordExecutionResult(job.id(), job.guard(), done, OWNER);
        assertTrue(changed.accepted(), changed.toString());
        jobs.tick();
        var result = jobs.query(job.id(), OWNER);
        assertEquals(Jobs.State.SUCCEEDED, result.state());
        assertEquals(2, result.fulfilled());
        assertEquals(6, result.effects());
        assertEquals(Jobs.Code.DUPLICATE, jobs.recordExecutionResult(job.id(), result.guard(), done, OWNER).code());
        assertEquals(result, JobCodec.job(StrictJson.object(JobCodec.job(result))));
        assertEquals(result, reopen().query(job.id(), OWNER));
        assertThrows(SecurityException.class, () -> new JobLeaseOwners(jobs, CLOCK)
                .execution(Procedure.child(bound, supply.capability()), new RunCorrelation(id, supply, null)));
    }
    @Test void crashAtTheHandoffPreservesTheOriginalEffectsWithoutReissuingWork() throws Exception {
        var jobs = reopen();
        var job = assign(jobs);
        var rows = effects(job.current().id()).subList(0, 4);
        assertTrue(jobs.recordExecutionResult(job.id(), job.guard(), report(job, rows, false), OWNER).accepted());
        jobs.tick();
        var reopened = reopen();
        reopened.tick();
        var after = reopened.query(job.id(), OWNER);
        assertEquals(Jobs.State.INTERRUPTED, after.state());
        assertTrue(after.current().uncertain());
        assertThrows(SecurityException.class, () -> new JobLeaseOwners(reopened, CLOCK)
                .execution(Procedure.child(bound, consume.capability()), new RunCorrelation(job.current().id(), consume, null)));
        assertEquals(rows, after.current().resourceReceipts());
        assertEquals(1, after.fulfilled());
        assertEquals(4, after.effects());
        assertEquals(after, JobCodec.job(StrictJson.object(JobCodec.job(after))));
        assertFalse(reopened.assign(job.id(), after.guard(), UUID.randomUUID(), ACTOR, null, List.of(),
                job.allowance(), OWNER).accepted());
    }

    @Test void anInstalledRecipeChangeBlocksTheAdmittedGraphAndNeverStartsResearch() {
        var initial = observed();
        var changed = new ObservationSnapshot(initial.reference(), initial.status(), initial.targetIdentity(), 1, 1,
                Map.of("ready_roles", 1L, "unsupported_recipes", 1L));
        assertEquals(ResolutionStatus.UNSUPPORTED_RUNTIME, resolver.resolve(bound, changed).routing().status());
        var parent = admit(program(false,false));
        assertEquals(parent, resolver.resolve(bound, initial).routing().artifact());
        var rejected = resolver.resolve(bound, changed);
        assertEquals(ResolutionStatus.INCOMPATIBLE, rejected.routing().status());
        assertEquals(Reason.DEPENDENCY_INCOMPATIBLE, rejected.routing().reason());
        assertNull(rejected.routing().artifact());
        assertEquals(parent, rejected.candidates().getFirst().ref());
        catalog.hidden.add(supply);
        assertEquals(Reason.KNOWLEDGE_REQUIRED, resolver.resolve(bound, changed).routing().reason());
        catalog.hidden.clear();
        assertEquals(parent, resolver.resolve(bound, initial).routing().artifact());
    }

    @Test void environmentalRefusalsNeverBecomeLearningOpportunities() {
        var initial = observed();
        var cases = Map.of(Reason.AUTHORITY_DENIED, ResolutionStatus.UNAUTHORIZED,
                Reason.TARGET_UNAVAILABLE, ResolutionStatus.BLOCKED,
                Reason.UNSUPPORTED_PRIMITIVE, ResolutionStatus.UNSUPPORTED_RUNTIME,
                Reason.BUDGET_EXHAUSTED, ResolutionStatus.BLOCKED,
                Reason.ARTIFACT_INCOMPATIBLE, ResolutionStatus.INCOMPATIBLE);
        cases.forEach((reason, status) -> {
            var snapshot = new ObservationSnapshot(initial.reference(), initial.status(), initial.targetIdentity(), 1, 1,
                    Map.of("ready_roles", 1L, "blocked_" + reason.name(), 1L));
            var decision = resolver.resolve(bound, snapshot);
            assertEquals(status, decision.routing().status());
            assertEquals(reason, decision.routing().reason());
            assertNull(decision.routing().artifact());
        });
    }

    private final RuntimeSnapshot runtime = new RuntimeSnapshot("minecraft-26.3", PlanningGoals.catalog(), GatewayPrimitives.instance());
    private final ResearchAdmissionController.DecisionGuard guard = new ResearchAdmissionController.DecisionGuard();
    private void existingMethods(VersionedSkillRepository repository) {
        var check = new EvidenceRef("unit", "fixture", "isolated");
        for (var child : List.of(supply, consume)) {
            var decision = new AdmissionDecision(UUID.randomUUID(), OWNER,
                    new EvidenceBundle(check, check, check, "c".repeat(64)));
            guard.issue(decision);
            assertEquals(PublishStatus.ADMITTED, repository.publish(catalog.entries.get(child), decision,
                    new Provenance(1, null, "compiler:1", "minecraft-26.3", OWNER.scope().worldId(), List.of(),
                            List.of(check))).status());
        }
    }
    private BoundedSkillExecutor interpreter(ResearchAdmissionController.TrialArtifacts artifacts,
                ResearchAdmissionController.TrialGrants grants, ValidatedRequest request, Runnable released) {
        var control = new BoundedSkillExecutor.ControlPolicy() {
            public boolean mayInspect(TrustedContext caller, TrustedContext owner, UUID id) { return caller.equals(owner); }
            public boolean mayCancel(TrustedContext caller, TrustedContext owner, UUID id) { return caller.equals(owner); }
        };
        return new BoundedSkillExecutor(artifacts, PlanningGoals.catalog(), GatewayPrimitives.instance(),
                (a,r,c) -> !catalog.hidden.contains(r), grants, control, new CropFixtureRunner.FakeProcedure(request),
                id -> released.run(), CLOCK, () -> 1, new BoundedSkillExecutor.Settings(8, 16, 64, 64));
    }
    private CapabilityResolver.Engine route(VersionedSkillRepository repository) {
        return new CapabilityResolver.Engine(PlanningGoals.catalog(), GatewayPrimitives.instance(),
                CapabilityResolver.exactCatalog(repository), null, PlanningGoals.support(), (a,c) -> c.equals(OWNER),
                (a,r,c) -> !catalog.hidden.contains(r), (a,e,c) -> c.equals(OWNER),
                CapabilityResolver.cropPrerequisites(), () -> 1, CapabilityResolver.Limits.defaults());
    }
    private ResearchAdmissionController.Status research(VersionedSkillRepository repository, Runnable released) {
        var generation = new ResearchChecks.Model(program(false, false));
        var staging = new ResearchAdmissionController.TrialArtifacts(repository);
        var grants = new ResearchAdmissionController.TrialGrants(CLOCK);
        var resolver = route(repository);
        var controller = new ResearchAdmissionController(PlanningGoals.catalog(), GatewayPrimitives.instance(),
                repository, generation, new CropFixtureRunner(staging, PlanningGoals.catalog(), GatewayPrimitives.instance(),
                        (a,r,c) -> !catalog.hidden.contains(r), Runnable::run, CLOCK),
                new ResearchAdmissionController.ExecutorTrialPort(interpreter(staging, grants, bound, released)),
                staging, grants, ResearchAdmissionController.repositoryPublication(repository, Runnable::run),
                guard, resolver, (a,c) -> c.equals(OWNER), (a,e,c) -> c.equals(OWNER), CLOCK, Runnable::run,
                new ResearchAdmissionController.Settings(1, 8, 2048));
        var before = resolver.resolve(bound, observed());
        assertEquals(ResolutionStatus.MISSING_IMPLEMENTATION, before.routing().status());
        var attempt = controller.startMissing(before, bound, envelope());
        assertNotNull(generation.lastRequest);
        assertTrue(generation.lastRequest.primitives().isEmpty());
        assertEquals(Set.of(supply, consume), Set.copyOf(generation.lastRequest.dependencies().stream()
                .map(ArtifactDescriptor::ref).toList()));
        boolean trial = false;
        for (int i = 0; i < 100; i++) {
            var status = attempt.tick(OWNER);
            if (status.phase() == ResearchAdmissionController.Phase.TRIALING) {
                trial = true;
                assertTrue(repository.find(status.candidate()).isEmpty());
            }
            if (status.phase() == ResearchAdmissionController.Phase.TERMINAL) {
                assertTrue(trial, status.toString());
                assertEquals(1, status.outcome().modelCalls());
                return status;
            }
        }
        throw new AssertionError("Procedure did not settle");
    }
    @org.junit.jupiter.api.io.TempDir java.nio.file.Path world;
    @Test void trialPublicationAndOfflineExecutionUseTheSameContentAndFreshBindings() throws Exception {
        ArtifactRef parent;
        try (var repo = VersionedSkillRepository.open(world, runtime, Limits.defaults(), guard,
                TrustedContext::equals, FaultInjector.none())) {
            existingMethods(repo);
            var result = research(repo, () -> {});
            assertEquals(ResearchStatus.ADMITTED, result.outcome().status(), result.toString());
            parent = result.candidate();
            assertEquals(parent, result.outcome().artifact());
            assertEquals(6, result.committedEffects());
            assertEquals(6, result.resourceReceipts().size());
            assertEquals(18, result.usage().get(Budgets.Kind.COMMITTED_EFFECTS));
            assertNotEquals(result.outcome().evidence(), repo.resolve(parent).admission().evidence());
            assertEquals(parent, route(repo).resolve(bound, observed()).routing().artifact());
        }
        try (var repo = VersionedSkillRepository.open(world, runtime, Limits.defaults(), guard,
                TrustedContext::equals, FaultInjector.none())) {
            assertTrue(repo.resolve(parent).usable());
            var fresh = new ValidatedRequest(Procedure.request(ACTOR, SOURCE, "oak_planks", TARGET, "stick", RELAY),
                    OWNER, bound.observation());
            assertEquals(parent, route(repo).resolve(fresh, observed()).routing().artifact());
            var interpreter = interpreter(new ResearchAdmissionController.TrialArtifacts(repo),
                    new ResearchAdmissionController.TrialGrants(CLOCK), fresh, () -> {});
            var correlation = new RunCorrelation(UUID.randomUUID(), parent, null);
            var limits = envelope().trial();
            var started = interpreter.startAdmitted(fresh, parent, correlation, limits, new Budgets.Ledger(limits.total(), CLOCK));
            var run = assertInstanceOf(BoundedSkillExecutor.Started.class, started).run();
            for (int i = 0; i < 100; i++) {
                var progress = run.tick(OWNER);
                if (progress.phase() != BoundedSkillExecutor.Phase.TERMINAL) continue;
                assertEquals(ExecutionStatus.SUCCEEDED, progress.summary().outcome().status());
                assertEquals(List.of(supply, consume), progress.trace().stream().filter(t -> t.event().equals("call"))
                        .map(BoundedSkillExecutor.Trace::artifact).toList());
                assertEquals(2, Procedure.quantity(fresh, correlation.runId(), progress.summary().resourceReceipts()));
                assertFalse(ResourceDelivery.completed(bound, correlation.runId(), List.of(), progress.summary().resourceReceipts()));
                return;
            }
            fail("Offline execution did not settle");
        }
    }
    @Test void revokedChildLeavesOneWitnessedObligationAndNoAdmission() throws Exception {
        try (var repo = VersionedSkillRepository.open(world, runtime, Limits.defaults(), guard,
                TrustedContext::equals, FaultInjector.none())) {
            existingMethods(repo);
            var status = research(repo, () -> catalog.hidden.add(consume));
            assertEquals(Reason.KNOWLEDGE_REQUIRED, status.outcome().reason());
            assertFalse(status.outcome().published());
            assertTrue(repo.find(status.candidate()).isEmpty());
            assertEquals(3, status.committedEffects());
            assertEquals(1, Procedure.quantity(bound, status.resourceReceipts().getFirst().runId(), status.resourceReceipts()));
        }
    }
    @Test void failedManifestPublicationPreservesTrialEffectsWithoutPublishingTheParent() throws Exception {
        var fail = new java.util.concurrent.atomic.AtomicBoolean();
        ArtifactRef parent;
        try (var repo = VersionedSkillRepository.open(world, runtime, Limits.defaults(), guard,
                TrustedContext::equals, at -> {
                    if (fail.get() && at == FaultPoint.BEFORE_MANIFEST_REPLACE) throw new java.io.IOException("Test failure");
                })) {
            existingMethods(repo);
            fail.set(true);
            var status = research(repo, () -> {});
            parent = status.candidate();
            assertFalse(status.outcome().published());
            assertEquals(Reason.STORAGE_UNAVAILABLE, status.outcome().reason());
            assertEquals(6, status.committedEffects());
            assertEquals(2, Procedure.quantity(bound, status.resourceReceipts().getFirst().runId(), status.resourceReceipts()));
        }
        try (var repo = VersionedSkillRepository.open(world, runtime, Limits.defaults(), guard,
                TrustedContext::equals, FaultInjector.none())) {
            assertTrue(repo.find(parent).isEmpty());
            assertTrue(repo.resolve(supply).usable());
            assertTrue(repo.resolve(consume).usable());
        }
    }
}
