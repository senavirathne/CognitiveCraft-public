package dev.aivillages.core.kernel;

import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.function.BooleanSupplier;
import static dev.aivillages.core.kernel.Budgets.Kind;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Jobs.*;
import static dev.aivillages.core.kernel.Outcomes.*;

/** A-owned mapping from an accepted native proposal to the original Job and one-shot effect permits. */
public final class LogisticsRuntimeAdapter {
    private static final String VERSION = "native-logistics/1";
    private final JobLifecycleStore jobs;
    private final Clock clock;
    private record Pending(TrustedContext origin, CapabilityRequest invocation, Change change) { }
    private final Map<UUID, Pending> submitting = new LinkedHashMap<>();
    private final Map<UUID, AttemptOwner> active = new LinkedHashMap<>();
    private final Map<UUID, EvidenceRef> completions = new LinkedHashMap<>();

    public LogisticsRuntimeAdapter(JobLifecycleStore jobs, Clock clock) {
        this.jobs = Objects.requireNonNull(jobs);
        this.clock = Objects.requireNonNull(clock);
        jobs.logisticsCompletion((job, report) -> report.terminal().completion().equals(completions.get(job.id())));
    }

    public static Map<LogisticsInvocation.Mode, ArtifactRef> compileMethods() {
        var catalog = LogisticsInvocation.catalog(ignored -> java.util.Optional.empty());
        var compiler = new SkillCompiler(catalog, GatewayPrimitives.logisticsCatalog(),
                ignored -> java.util.Optional.empty());
        var methods = new EnumMap<LogisticsInvocation.Mode, ArtifactRef>(LogisticsInvocation.Mode.class);
        for (var mode : LogisticsInvocation.Mode.values()) {
            var signature = GatewayPrimitives.logistics(mode);
            var args = new LinkedHashMap<String, Object>();
            signature.parameters().forEach(param -> args.put(param.name(), Map.of("param", param.name())));
            var call = Map.of("op", "call", "kind", "primitive", "id", signature.id(), "version", signature.version(),
                    "fingerprint", signature.fingerprint(), "args", args, "into", "observed");
            var ir = StrictJson.canonical(Map.of("schema", 1, "capability", mode.spec().id().name(),
                    "capabilityVersion", mode.spec().id().version(), "dependencies", List.of(),
                    "body", List.of(call, Map.of("op", "result", "value", Map.of("local", "observed")))));
            var result = compiler.compile(ir);
            if (!(result instanceof SkillCompiler.Success verified))
                throw new IllegalStateException("Native logistics method compilation failed for " + mode + " " + result);
            methods.put(mode, verified.skill().artifact().descriptor().ref());
        }
        return Map.copyOf(methods);
    }

    public Change submit(UUID proposal, CapabilityRequest request, TrustedContext origin,
            ObservationRef observed, Budgets.Limits allowance) {
        Objects.requireNonNull(proposal);
        if (!LogisticsInvocation.valid(request)) return rejected(Reason.REQUEST_INVALID);
        if (jobs.ready()) submitting.clear();
        var previous = jobs.bySubmission(proposal, origin).orElse(null);
        if (previous != null) return previous.origin().equals(origin) && previous.request().request().equals(request)
                ? new Change(Code.DUPLICATE, previous, null, 0) : rejected(Reason.STALE_OBSERVATION);
        var pending = submitting.get(proposal);
        if (pending != null) return pending.origin().equals(origin) && pending.invocation().equals(request)
                ? pending.change() : rejected(Reason.STALE_OBSERVATION);
        var change = jobs.create(identity("root", proposal, 0), proposal, request, origin, observed, allowance, List.of());
        if (change.code() == Code.PENDING) submitting.put(proposal, new Pending(origin, request, change));
        return change;
    }

    public Change assign(Job job) {
        if (LogisticsInvocation.of(job.request().request()) == null || job.state() != State.READY || !job.attempts().isEmpty())
            return rejected(Reason.STALE_OBSERVATION);
        return jobs.assign(job.id(), job.guard(), identity("attempt", job.id(), 0), job.responsible(),
                null, List.of(), job.allowance(), job.origin());
    }

    public AttemptOwner open(Job job) {
        if (LogisticsInvocation.of(job.request().request()) == null || !jobs.logisticsMayAct(job))
            throw new IllegalStateException("Current assigned logistics Job required");
        return active.computeIfAbsent(job.id(), ignored -> new AttemptOwner(job));
    }

    private static Change rejected(Reason reason) { return new Change(Code.REJECTED, null, reason, 0); }

    private static UUID identity(String kind, UUID original, int ordinal) {
        return UUID.nameUUIDFromBytes((VERSION + "/" + kind + "/" + original + "/" + ordinal)
                .getBytes(StandardCharsets.UTF_8));
    }

    public final class AttemptOwner {
        private final Job original;
        private final Budgets.Ledger usage;
        private int nextEffect;
        private boolean stopped;

        private AttemptOwner(Job original) {
            this.original = original;
            usage = new Budgets.Ledger(original.current().allowance(), clock);
        }
        public Job original() { return original; }
        public UUID step() { return identity("step", original.id(), 0); }
        public UUID operation() { return identity("operation", original.current().id(), nextEffect); }
        public UUID token() { return identity("effect", operation(), 0); }
        public Budgets.Ledger usage() { return usage; }
        public boolean current() { return !stopped && jobs.logisticsMayAct(original); }

        /** Grant and allowance checks bracket the last reversible boundary. */
        public Budgets.Ledger.PhysicalEffect begin(UUID operation, BooleanSupplier grant) {
            if (!current() || !operation().equals(operation)) return null;
            if (!usage.canDebit(Kind.ATTEMPTED_EFFECTS, 1) || !usage.canDebit(Kind.COMMITTED_EFFECTS, 1))
                throw new Budgets.Exhausted();
            if (!grant.getAsBoolean() || !current()) return null;
            var permitted = usage.beginPhysicalEffect();
            nextEffect++;
            return permitted;
        }

        public Change checkpoint() { return record(null, null, null); }

        public Change publish(ExecutionStatus status, Reason reason, String evidence) {
            stopped = true;
            var result = record(status, reason, evidence);
            if (result.accepted()) active.remove(original.id(), this);
            return result;
        }

        private Change record(ExecutionStatus status, Reason reason, String evidence) {
            var job = jobs.query(original.id(), original.origin());
            if (job.current() == null || !original.current().id().equals(job.current().id())
                    || job.generation() != original.generation()) return rejected(Reason.STALE_OBSERVATION);
            var charged = usage.snapshot();
            long effects = charged.getOrDefault(Kind.COMMITTED_EFFECTS, 0L);
            var reference = status == ExecutionStatus.SUCCEEDED ? new EvidenceRef(evidence, VERSION, job.id().toString()) : null;
            var report = new Report(job.current().id(), job.generation(), effects, charged, List.of(),
                    status == null ? null : new Execution(status, reason, effects, reference));
            if (reference != null) completions.put(job.id(), reference);
            try { return jobs.recordExecutionResult(job.id(), job.guard(), report, job.origin()); }
            finally { completions.remove(job.id()); }
        }
    }
}
