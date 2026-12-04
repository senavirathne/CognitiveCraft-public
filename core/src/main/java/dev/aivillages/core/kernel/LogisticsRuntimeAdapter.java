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
import java.util.function.Function;
import dev.aivillages.core.kernel.runtime.evidence.NativeRecipeJournal;
import static dev.aivillages.core.kernel.Budgets.Kind;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Jobs.*;
import static dev.aivillages.core.kernel.Outcomes.*;

/** A-owned mapping from an accepted native proposal to the original Job and one-shot effect permits. */
public final class LogisticsRuntimeAdapter {
    private static final String VERSION = "native-logistics/1";
    private static final String SAVED_VERSION = "native-logistics-saves/1";
    private static final String AWAITING_SAVES = "journal-awaiting-saves:";
    private final JobLifecycleStore jobs;
    private final Clock clock;
    private record Pending(TrustedContext origin, CapabilityRequest invocation, Change change) { }
    private final Map<UUID, Pending> submitting = new LinkedHashMap<>();
    private final Map<UUID, AttemptOwner> active = new LinkedHashMap<>();
    private final Map<UUID, EvidenceRef> completions = new LinkedHashMap<>();

    public LogisticsRuntimeAdapter(JobLifecycleStore jobs, Clock clock) {
        this(jobs, clock, ignored -> null);
    }

    /** The host registers one saved-evidence reader at composition time. */
    public LogisticsRuntimeAdapter(JobLifecycleStore jobs, Clock clock, Function<Job, String> savedEvidence) {
        this.jobs = Objects.requireNonNull(jobs);
        this.clock = Objects.requireNonNull(clock);
        jobs.logisticsCompletion((job, report) -> report.terminal().completion().equals(completions.get(job.id())),
                Objects.requireNonNull(savedEvidence));
    }

    public Change settleSaved(Job original) {
        return jobs.settleLogistics(original.id(), original.guard(), original.origin());
    }

    public static String awaitingSaves(String resultDigest) {
        if (!digest(resultDigest)) throw new IllegalArgumentException("Expected original result digest");
        return AWAITING_SAVES + resultDigest;
    }

    public static boolean needsSavedSettlement(Job job) {
        var attempt = job.current();
        var invocation = LogisticsInvocation.of(job.request().request());
        if (invocation == null || invocation.mode().movesOnly() || job.state() != State.SUCCEEDED
                || attempt == null || attempt.open() || attempt.effects() == 0 || attempt.credited() != 0
                || job.cancellationOutcome() != null || attempt.terminal().status() != ExecutionStatus.SUCCEEDED) return false;
        var completion = attempt.terminal().completion();
        return VERSION.equals(completion.validatorVersion()) && job.id().toString().equals(completion.scope())
                && completion.id().startsWith(AWAITING_SAVES) && digest(completion.id().substring(AWAITING_SAVES.length()));
    }

    static EvidenceRef savedCompletion(Job job, String digest) {
        return digest(digest) ? new EvidenceRef("journal-saved:" + digest, SAVED_VERSION,
                job.id() + ":" + job.current().id()) : null;
    }

    public static boolean savedSettlement(Job job, Attempt attempt) {
        var invocation = LogisticsInvocation.of(job.request().request());
        if (invocation == null || invocation.mode().movesOnly() || job.state() != State.SUCCEEDED
                || attempt == null || !attempt.equals(job.current()) || attempt.open() || attempt.effects() == 0
                || job.cancellationOutcome() != null || attempt.terminal().status() != ExecutionStatus.SUCCEEDED) return false;
        var evidence = attempt.terminal().completion();
        return SAVED_VERSION.equals(evidence.validatorVersion())
                && evidence.scope().equals(job.id() + ":" + attempt.id())
                && evidence.id().startsWith("journal-saved:") && digest(evidence.id().substring("journal-saved:".length()))
                && attempt.credited() == ((IntValue) job.request().request().arguments().get("amount")).value();
    }

    private static boolean digest(String value) { return value != null && value.matches("[a-f0-9]{64}"); }

    /** Rebind the journal row to the exact original assignment and bounded effect ordinal. */
    public static boolean originalEffect(Job job, NativeRecipeJournal.Entry row) {
        var effect = row.intent();
        var attempt = job.current();
        if (attempt == null || row.result() == null) return false;
        long ordinal = row.result().usage().getOrDefault(Kind.ATTEMPTED_EFFECTS, 0L) - 1;
        return ordinal >= 0 && ordinal < attempt.allowance().maximum(Kind.ATTEMPTED_EFFECTS)
                && effect.root().equals(job.id()) && effect.attempt().equals(attempt.id())
                && effect.generation() == attempt.generation()
                && effect.step().equals(identity("step", job.id(), 0))
                && effect.operation().equals(identity("operation", attempt.id(), Math.toIntExact(ordinal)))
                && effect.token().equals(identity("effect", effect.operation(), 0));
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

    /** Closes an assigned attempt that was cancelled before any native run opened it, with zero effects. */
    public Change closeUnopened(Job observed) {
        if (LogisticsInvocation.of(observed.request().request()) == null || active.containsKey(observed.id()))
            return rejected(Reason.STALE_OBSERVATION);
        var job = jobs.query(observed.id(), observed.origin());
        var attempt = job.current();
        if (job.state() != State.CANCELLING || attempt == null || !attempt.open() || attempt.effects() != 0 || attempt.uncertain()
                || !attempt.executions().isEmpty() || job.generation() != observed.generation())
            return rejected(Reason.STALE_OBSERVATION);
        var report = new Report(attempt.id(), job.generation(), 0, Map.of(), List.of(),
                new Execution(ExecutionStatus.CANCELLED, Reason.CANCELLED, 0, null));
        return jobs.recordExecutionResult(job.id(), job.guard(), report, job.origin());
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
