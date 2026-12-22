package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.interaction.AssistanceRuntimeAdapter;
import java.time.Clock;
import dev.aivillages.core.kernel.runtime.activity.*;
import java.util.*;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentLinkedQueue;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Jobs.*;
import static dev.aivillages.core.kernel.Outcomes.*;

/**
 * Sole game-thread job owner. One immutable publication/acknowledgement is in
 * flight. Storage and cancellation ports must be asynchronous/nonblocking.
 * No method executes, dispatches, observes inventory, or calls a model.
 */
public final class JobLifecycleStore {
    @FunctionalInterface public interface Storage {
        CompletionStage<Snapshot> replace(Snapshot expected, Snapshot next);
    }
    public interface Policy {
        boolean mayRead(TrustedContext caller, Job job);
        boolean mayControl(TrustedContext caller, Job job);
        boolean controls(ActorRef actor, TrustedContext origin);
    }
    @FunctionalInterface public interface CancellationPort { void request(Cancellation cancellation); }
    public static Policy privateJobs(java.util.function.BiPredicate<ActorRef, TrustedContext> control) {
        Objects.requireNonNull(control);
        return new Policy() {
            public boolean mayRead(TrustedContext caller, Job job) { return job.origin().equals(caller); }
            public boolean mayControl(TrustedContext caller, Job job) { return job.origin().equals(caller); }
            public boolean controls(ActorRef actor, TrustedContext origin) { return control.test(actor, origin); }
        };
    }
    private record Written(Snapshot snapshot, Throwable error, long completedAt, long completedNanos) { }
    public record PublicationTiming(long revision,long durationNanos){}
    private final ArrayDeque<PublicationTiming> publicationTimings=new ArrayDeque<>();
    /** The job instances of the last snapshot that passed validation; see validateSnapshot. */
    private Set<Job> validatedJobs=Set.of();
    private static Set<Job> identitySet(List<Job> jobs) {
        Set<Job> result=Collections.newSetFromMap(new IdentityHashMap<>());result.addAll(jobs);return result;
    }
    private long publicationStartedNanos;
    /** Bounded diagnostic durations only; these records grant no acknowledgement or effect authority. */
    public List<PublicationTiming> publicationTimings(){thread();return List.copyOf(publicationTimings);}
    private static final class Limited extends RuntimeException {
        final Reason reason;
        Limited(Reason reason) { this.reason = reason; }
    }
    private final class Work {
        int edges;
        void edge() { if (edges == settings.edges()) throw new Limited(Reason.BUDGET_EXHAUSTED); edges++; }
    }
    private final Storage storage;
    private final Policy policy;
    private final CancellationPort cancellations;
    private final CapabilityCatalog capabilities;
    private final RequestEnvironment environment;
    private final Clock clock;
    private final Settings settings;
    private final Thread gameThread = Thread.currentThread();
    private final ConcurrentLinkedQueue<Written> writes = new ConcurrentLinkedQueue<>();
    private Snapshot state, pending;
    private Runnable afterWrite;
    private long deadline;
    private boolean fenced, readOnly;
    private Reason failure;
    private RecoveryEvidenceAuthority recoveryAuthority;
    private record Reassignment(UUID attempt,long generation,ActorRef from,ActorRef to,TrustedContext origin) { }
    private final Map<UUID,Reassignment> reassignments = new HashMap<>();
    private boolean explicitReassignment;
    public record PublicationObservation(Snapshot before,Snapshot requested) { }
    private java.util.function.Consumer<PublicationObservation> publicationObserver;
    /** Optional trusted diagnostics before storage submission; the requested snapshot is not a durable acknowledgement. */
    public void observePublications(java.util.function.Consumer<PublicationObservation> observer) { thread();publicationObserver=observer; }
    /** Runtime composition enables guarded retries; old standalone callers remain compatible. */
    public void requireExplicitReassignment() { thread(); explicitReassignment = true; }
    /** One process-local owner policy per bounded Job. This grants no effect or settlement evidence. */
    public boolean authorizeReassignment(UUID id, Guard expected, ActorRef successor, TrustedContext caller) {
        thread(); Job job=controlled(id,caller);
        if(job==null || successor==null || !ready() || !job.guard().equals(expected) || job.cancellationOutcome()!=null
                || job.request().request().heldTable()
                || job.state()!=State.INTERRUPTED && job.state()!=State.READY
                || job.current()==null || clock.millis()>job.allowance().deadlineEpochMillis()
                || !policy.controls(successor,job.origin())
                || !job.current().worker().dimension().equals(successor.dimension())
                || job.current().worker().equals(successor)
                || job.current().worker().entityId().equals(successor.entityId()))return false;
        if(!reassignments.containsKey(id) && reassignments.size()>=settings.total())return false;
        var old=job.current();
        reassignments.put(id,new Reassignment(old.id(),old.generation(),old.worker(),successor,job.origin()));
        return true;
    }
    private java.util.function.BiPredicate<Job,Report> logisticsCompletion;
    private java.util.function.Function<Job,String> logisticsSavedEvidence;
    void logisticsCompletion(java.util.function.BiPredicate<Job,Report> verifier,
                             java.util.function.Function<Job,String> savedEvidence) {
        thread();
        if (logisticsCompletion != null) throw new IllegalStateException("Logistics owner already attached");
        logisticsCompletion = Objects.requireNonNull(verifier);
        logisticsSavedEvidence = Objects.requireNonNull(savedEvidence);
    }

    /** The original owner receives credit only after the registered host has verified every save. */
    Change settleLogistics(UUID id, Guard expected, TrustedContext caller) {
        thread();
        var work = new Work();
        var job = controlled(id, caller);
        if (job == null || !job.origin().equals(caller)) return reject(Reason.AUTHORITY_DENIED, work);
        var attempt = job.current();
        if (LogisticsRuntimeAdapter.savedSettlement(job, attempt)) return duplicate(job, work);
        var denied = guard(job, expected, work);
        if (denied != null) return denied;
        if (logisticsSavedEvidence == null || !LogisticsRuntimeAdapter.needsSavedSettlement(job))
            return reject(Reason.STALE_OBSERVATION, work);
        var evidence = LogisticsRuntimeAdapter.savedCompletion(job, logisticsSavedEvidence.apply(job));
        if (evidence == null) return reject(Reason.INTERRUPTED, work);
        long credit = ((IntValue) job.request().request().arguments().get("amount")).value();
        var terminal = new Execution(ExecutionStatus.SUCCEEDED, null, attempt.effects(), evidence);
        var edit = new Edit(job);
        edit.attempts = List.of(attempt(attempt, attempt.executions(), attempt.usage(), attempt.receipts(), attempt.effects(),
                credit, terminal, false, attempt.cancellationDeliveries()));
        var changed = edit.finish(EventKind.RECONCILED, settings.events());
        var rows = rows();
        rows.put(id, changed);
        return publish(rows, state.allocations(), changed, null, work.edges);
    }

    private boolean assignmentPolicy(Job job,ActorRef worker) {
        if(!explicitReassignment || job.current()==null)return true;
        var old=job.current();var grant=reassignments.get(job.id());
        if(grant!=null && grant.attempt().equals(old.id()) && grant.generation()==job.generation()
                && grant.from().equals(old.worker()) && grant.origin().equals(job.origin()))
            return grant.to().equals(worker) && policy.controls(worker,job.origin());
        return old.worker().equals(worker);
    }
    private java.util.function.BiPredicate<CapabilityId,Long> activityOperations=(cap,q)->LogAcquisition.is(cap)||CropDelivery.ID.equals(cap);
    private boolean activityOperationsAttached;
    private ActivityRuntime.SemanticAdapter activityAdapter=ActivityRuntime.SemanticAdapter.unavailable();
    private boolean activityAdapterAttached;
    /** Trusted host advertises only independently implemented operations; unavailable shapes remain data. */
    public void activityOperations(java.util.function.BiPredicate<CapabilityId,Long> available) {
        thread();if(activityOperationsAttached)throw new IllegalStateException("Activity host policy already attached");
        activityOperations=Objects.requireNonNull(available);activityOperationsAttached=true;
    }
    /** Trusted runtime composition, disabled until the native validation and acknowledgement port is attached. */
    public void activityAdapter(ActivityRuntime.SemanticAdapter adapter) {
        thread();
        if(activityAdapterAttached)throw new IllegalStateException("Activity native adapter already attached");
        activityAdapter=Objects.requireNonNull(adapter);
        activityAdapterAttached=true;
    }
    public boolean productionPlanningReady(){thread();return activityAdapterAttached;}
    private JobHistory history;
    private JobArchive archiving;
    private Snapshot indexed;
    private Map<TrustedContext, List<Job>> dispatchIndex = Map.of();
    private java.util.function.Predicate<Snapshot> retentionGuard = next -> true;
    /** Trusted nonblocking pin publication, checked before any new job snapshot can be used. */
    public void retentionGuard(java.util.function.Predicate<Snapshot> guard) { thread(); retentionGuard = Objects.requireNonNull(guard); }

    public JobLifecycleStore(Snapshot initial, Storage storage, Policy policy,
                             CancellationPort cancellations, CapabilityCatalog capabilities,
                             RequestEnvironment environment, Clock clock, Settings settings,
                             boolean readOnly) {
        this.state = Objects.requireNonNull(initial); this.storage = Objects.requireNonNull(storage);
        this.policy = Objects.requireNonNull(policy); this.cancellations = Objects.requireNonNull(cancellations);
        this.capabilities = Objects.requireNonNull(capabilities); this.environment = Objects.requireNonNull(environment);
        this.clock = Objects.requireNonNull(clock); this.settings = Objects.requireNonNull(settings);
        this.readOnly = readOnly;
        validateSnapshot(initial, settings);
        validatedJobs = identitySet(initial.jobs());
        if (!readOnly) {
            var rows = rows();
            boolean changed = false;
            for (Job job : initial.jobs()) if (job.state() == State.ACTIVE || job.state() == State.CANCELLING
                    || job.current() != null && job.current().open() && job.state() != State.INTERRUPTED
                    || job.preparation()!=null && !job.state().terminal() && job.state()!=State.INTERRUPTED) {
                var edit = new Edit(job);
                edit.state = State.INTERRUPTED; edit.reason = Reason.INTERRUPTED;
                var attempts = new ArrayList<>(job.attempts());
                if (!attempts.isEmpty()) {
                    Attempt a = attempts.getLast();
                    attempts.set(attempts.size() - 1, attempt(a, a.executions(), a.usage(), a.receipts(),
                            a.effects(), a.credited(), a.terminal(), true, a.cancellationDeliveries()));
                }
                edit.attempts = attempts;
                rows.put(job.id(), edit.finish(EventKind.RESTORED, settings.events())); changed = true;
            }
            if (changed) publish(rows, state.allocations(), null, null, 0);
        }
    }
    private boolean storageReady() { return !readOnly && !fenced && pending == null && (history==null || history.ready()); }
    public boolean ready() { thread(); return storageReady() && archiving==null; }
    public Reason unavailableReason() {
        thread(); return readOnly || fenced || history!=null && !history.ready() ? Reason.STORAGE_UNAVAILABLE
                : pending != null || archiving!=null ? Reason.BUDGET_EXHAUSTED : null;
    }
    public Reason lastFailure() { thread(); return failure; }
    /** Trusted composition/retention seam, not an unscoped player query. */
    public Snapshot snapshot() { thread(); return state; }
    public Settings settings() { return settings; }
    public boolean deadlineExpired(UUID root,TrustedContext caller){thread();return clock.millis()>=query(root,caller).allowance().deadlineEpochMillis();}
    public void attachHistory(JobHistory history) {
        thread();if(this.history!=null)throw new IllegalStateException("Job history already attached");
        this.history=Objects.requireNonNull(history);
    }
    boolean beginArchive(JobArchive client,Snapshot expected) {
        thread();if(!ready() || state!=expected)return false;archiving=Objects.requireNonNull(client);return true;
    }
    boolean archiveHeldBy(JobArchive client){thread();return archiving==client;}
    void endArchive(JobArchive client) {
        thread();if(archiving==client)archiving=null;else if(archiving!=null)throw new IllegalStateException("Job archive capture owner");
    }
    /** Only this owner's process-bound archive acknowledgement may remove a closed hot component. */
    public boolean archive(JobArchive.Publication publication) {
        thread();if(!storageReady() || publication==null || !publication.permits(this,state))return false;
        Set<UUID> ids=publication.ids();var rows=rows();ids.forEach(rows::remove);
        var allocations=state.allocations().stream().filter(a->!ids.contains(a.producer()) && !ids.contains(a.demand())).toList();
        return publish(rows,allocations,null,null,0,true).code()==Code.PENDING;
    }

    /** One process-local recovery client; Jobs remains the sole durable publisher. */
    public RecoveryEvidenceAuthority attachRecovery(TrustedStoppedSource source) {
        thread();
        if (recoveryAuthority != null) throw new IllegalStateException("Recovery owner already attached");
        recoveryAuthority = Jobs.recoveryEvidenceAuthority(source);
        return recoveryAuthority;
    }

    /** Disposable private index; rebuilt only when the authoritative publication changes. */
    public DispatchPage dispatchPage(TrustedContext caller, UUID after, int maximum) {
        thread();
        if (!sameWorld(caller)) throw new SecurityException("Dispatch scope");
        if (maximum < 1 || maximum > 4) throw new IllegalArgumentException("Dispatch page bound");
        if (indexed != state) {
            var groups = new HashMap<TrustedContext, List<Job>>();
            for (Job job : state.jobs()) groups.computeIfAbsent(job.origin(), ignored -> new ArrayList<>()).add(job);
            dispatchIndex = Map.copyOf(groups); indexed = state;
        }
        List<Job> own = dispatchIndex.getOrDefault(caller, List.of());
        if (own.isEmpty()) return new DispatchPage(List.of(), 0);
        int at = 0;
        if (after != null) {
            int low = 0, high = own.size();
            while (low < high) { int mid = (low + high) >>> 1;
                if (own.get(mid).id().toString().compareTo(after.toString()) <= 0) low = mid + 1; else high = mid; }
            at = low % own.size();
        }
        var found = new ArrayList<Job>();
        for (int n = 0; n < Math.min(maximum, own.size()); n++) {
            Job job = own.get((at + n) % own.size());
            if (policy.mayRead(caller, job) && policy.mayControl(caller, job)) found.add(job);
        }
        return new DispatchPage(found, own.size());
    }
    /** Preview only: the assign operation revalidates this binding and never trusts a preview. */
    public ValidatedRequest bindWorker(UUID id, Guard expected, ActorRef worker, TrustedContext caller) {
        thread(); Job job = controlled(id, caller);
        if (job == null || !job.guard().equals(expected) || !policy.controls(worker, job.origin())
                || !assignmentPolicy(job,worker) || job.activity()!=null && !job.responsible().equals(worker))
            throw new SecurityException("Current assignment authority required");
        return remainingRequest(job, worker);
    }
    /** Remaining inherited envelope, including open reservations and ancestor consumption. */
    public Budgets.Limits remainingAllowance(UUID id, TrustedContext caller) {
        thread(); Job job = controlled(id, caller);
        if (job == null) throw new SecurityException("Job budget unavailable");
        var maxima = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class);
        var rows = rows();
        for (Budgets.Kind kind : Budgets.Kind.values()) {
            long value = Long.MAX_VALUE;
            for (Job ancestor : ancestors(id, rows)) value = Math.min(value, available(ancestor.id(), kind, rows));
            maxima.put(kind, Math.max(0, value));
        }
        long deadline=job.allowance().deadlineEpochMillis();var stopped=job.current();
        if(stopped!=null && !stopped.open() && !stopped.uncertain() && stopped.terminal()!=null && stopped.terminal().status()==ExecutionStatus.INTERRUPTED
                && LogAcquisition.is(job.request().request().capability()) && ((IntValue)job.request().request().arguments().get("amount")).value()==2
                && job.attempts().size()==1 && stopped.effects()==3 && stopped.credited()==1) {
            for(var kind:Budgets.Kind.values())maxima.merge(kind,Math.max(0,stopped.allowance().maximum(kind)-stopped.usage().getOrDefault(kind,0L)),Math::min);
            deadline=Math.min(deadline,stopped.allowance().deadlineEpochMillis());
        }
        return new Budgets.Limits(maxima, deadline);
    }
    /** Returns no foreign assignment metadata. The guarded assign still repeats this test. */
    public boolean workerAvailable(ActorRef worker, TrustedContext origin) {
        thread();
        return policy.controls(worker, origin) && state.jobs().stream().flatMap(j -> j.attempts().stream())
                .noneMatch(a -> a.open() && usesActor(a, worker.entityId()));
    }
    private static boolean usesActor(Attempt attempt, UUID entity) {
        if (attempt.worker().entityId().equals(entity)) return true;
        var invocation = LogisticsInvocation.of(attempt.bound().request());
        return invocation != null && invocation.recipient() != null && invocation.recipient().entityId().equals(entity);
    }

    /** A private admission acknowledgement only. No pending job may be queried or used for control. */
    public boolean logisticsAdmissionPending(UUID id, TrustedContext caller) {
        thread();
        if (pending == null || readOnly || fenced || !sameWorld(caller) || clock.millis() >= deadline
                || find(id) != null) return false;
        for (var job : pending.jobs()) {
            if (job.id().equals(id)) {
                return job.revision() == 1 && job.origin().equals(caller) && policy.mayRead(caller, job)
                        && LogisticsInvocation.of(job.request().request()) != null;
            }
        }
        return false;
    }

    /** A status command may arrive after the saved credit write completes but before the next owner tick. */
    public Job logisticsStatus(UUID id, TrustedContext caller) {
        Job live = query(id, caller);
        if (pending == null || writes.peek() == null || afterWrite != null
                || !LogisticsRuntimeAdapter.needsSavedSettlement(live)) return live;
        for (Job next : pending.jobs()) {
            if (next.id().equals(id) && next.generation() == live.generation()
                    && next.current() != null && next.current().id().equals(live.current().id())
                    && LogisticsRuntimeAdapter.savedSettlement(next, next.current())) {
                // Only this game thread consumes the queue. The normal owner validates the
                // completed write, including failure, snapshot equality and deadline.
                tick();
                return query(id, caller);
            }
        }
        return live;
    }

    public Job query(UUID id, TrustedContext caller) {
        thread(); Job job = historicalFind(id);
        if (job == null || !sameWorld(caller) || !policy.mayRead(caller, job))
            throw new SecurityException("Job unavailable in your scope");
        return job;
    }
    /** Trusted IMP-023 disclosure only. This grant is never accepted by control, assignment or cancellation. */
    public record NamedReadGrant(UUID jobId, TrustedContext origin, Set<TrustedContext> readers) {
        public NamedReadGrant {
            Objects.requireNonNull(jobId); Objects.requireNonNull(origin);
            if (readers.size() > 8) throw new IllegalArgumentException("Named reader cap");
            readers = Set.copyOf(readers);
            if (readers.size() > 8 || readers.stream().anyMatch(c -> !c.scope().worldId().equals(origin.scope().worldId())))
                throw new IllegalArgumentException("Named job read grant");
        }
    }
    /** The scope owner revalidates current policy and original-owner consent before this host-only call. */
    public Job scopedQuery(UUID id, TrustedContext caller, NamedReadGrant grant) {
        thread(); Job job = historicalFind(id);
        if (job == null || caller == null || !sameWorld(caller) || grant == null
                || !grant.jobId().equals(id) || !grant.origin().equals(job.origin())
                || !policy.mayRead(caller, job) && !grant.readers().contains(caller))
            throw new SecurityException("Job unavailable in your named view");
        return job;
    }
    /** Coordination consumers obtain no grant from a guessed ID or read-only sharing. */
    public boolean mayControl(UUID id, long generation, TrustedContext caller) {
        thread(); Job job=find(id);
        ActorRef worker=job==null?null:job.current()==null?job.responsible():job.current().worker();
        return job!=null && job.generation()==generation && sameWorld(caller)
                && policy.mayControl(caller,job) && policy.controls(worker,job.origin());
    }
    /** Coordination hold only: never grants action authority, new claims or control of a foreign Job. */
    public boolean stopPending(UUID id, long generation, TrustedContext caller) {
        thread(); Job job=find(id);
        if(job==null || !sameWorld(caller) || !job.origin().equals(caller) || job.generation()!=generation
                || !policy.mayControl(caller,job) || job.current()==null || !job.current().open())return false;
        return job.state()==State.CANCELLING || job.state()==State.INTERRUPTED
                || !policy.controls(job.current().worker(),job.origin())
                || clock.millis()>=job.current().allowance().deadlineEpochMillis();
    }
    /** Fence cancellation as soon as Jobs accepts the write. */
    boolean logisticsMayAct(Job original) {
        thread();
        if (readOnly || fenced || !mayControl(original.id(), original.generation(), original.origin())
                || stopPending(original.id(), original.generation(), original.origin())) return false;
        Job live = find(original.id());
        if (live.state() != State.ACTIVE || live.current() == null || !live.current().open()
                || original.current() == null || !live.current().id().equals(original.current().id())) return false;
        return pending == null || pending.jobs().stream().noneMatch(row -> row.id().equals(live.id())
                && (row.state() == State.CANCELLING || row.state().terminal() || row.generation() != live.generation()));
    }
    public Optional<Job> bySubmission(UUID submission, TrustedContext caller) {
        thread();
        if(!sameWorld(caller))return Optional.empty();
        Job job=state.jobs().stream().filter(j->j.submissionId().equals(submission)).findFirst().orElse(null);
        if(job==null && history!=null)job=history.submission(submission);
        return job!=null && policy.mayRead(caller,job)?Optional.of(job):Optional.empty();
    }
    /** Trusted bootstrap retention predicate. It exposes no Job, actor, outcome or foreign context. */
    public boolean settledSubmission(UUID submission) {
        thread();Job job=state.jobs().stream().filter(j->j.submissionId().equals(submission)).findFirst().orElse(null);
        if(job==null && history!=null && history.ready())job=history.submission(submission);
        return job!=null && job.state().terminal() && job.attempts().stream().noneMatch(Attempt::open);
    }
    /** At most four private roots; binary archive lookup plus the existing bounded hot set. */
    public HistoryPage historyRoots(TrustedContext caller,int offset,int maximum) {
        thread();int bound=history==null?settings.total():JobHistory.JOBS+settings.total();
        if(!sameWorld(caller) || offset<0 || offset>bound || maximum<1 || maximum>4)
            throw new IllegalArgumentException("Private activity page bounds");
        List<Job> archived=history==null?List.of():history.rootRows(caller);
        List<Job> extra=state.jobs().stream().filter(j->j.parent()==null && j.origin().equals(caller)
                && (history==null || history.archived(j.id())==null)).toList();
        int[] positions=new int[extra.size()];
        for(int n=0;n<extra.size();n++) {
            String id=extra.get(n).id().toString();int low=0,high=archived.size();
            while(low<high){int middle=(low+high)>>>1;if(archived.get(middle).id().toString().compareTo(id)<0)low=middle+1;else high=middle;}
            positions[n]=low+n;
        }
        int total=archived.size()+extra.size(),end=Math.min(total,offset+maximum);var result=new ArrayList<Job>();
        for(int at=offset;at<end;at++) {
            Job selected=null;int archiveAt=at;
            for(int n=0;n<positions.length;n++) {
                if(positions[n]==at){selected=extra.get(n);break;}if(positions[n]<at)archiveAt--;
            }
            if(selected==null)selected=archived.get(archiveAt);
            if(policy.mayRead(caller,selected))result.add(selected);
        }
        return new HistoryPage(result,end,end<total);
    }
    public ReadyPage readyJobs(TrustedContext caller, int offset) {
        thread();
        if (!sameWorld(caller) || offset < 0) throw new SecurityException("Job query unavailable");
        // The cursor counts authorized rows only; it never exposes a foreign job ID.
        List<Job> visible = state.jobs().stream().filter(j -> policy.mayRead(caller, j)).toList();
        if (offset > visible.size()) throw new IllegalArgumentException("Ready cursor");
        List<Job> result = new ArrayList<>();
        int at = offset;
        if (!ready()) return new ReadyPage(result, at, at < visible.size(), 0);
        for (; at < visible.size(); at++) {
            Job job = visible.get(at);
            if (job.state() == State.READY && clock.millis() <= job.allowance().deadlineEpochMillis()) {
                if (result.size() == settings.ready()) break;
                result.add(job);
            }
        }
        return new ReadyPage(result, at, at < visible.size(), 0);
    }
    public Change create(UUID id, UUID submission, CapabilityRequest request, TrustedContext caller,
                         ObservationRef observation, Budgets.Limits allowance, List<UUID> dependencies) {
        return create(id,submission,request,caller,observation,allowance,dependencies,false);
    }
    public Change stageComposition(UUID id,CapabilityRequest request,TrustedContext caller,ObservationRef observation,Budgets.Limits allowance) {
        if(!request.capability().equals(WoodenAxeProduction.ID) && !request.capability().equals(CraftingTableProduction.ID) && !request.capability().equals(BirchPlankProduction.ID) && !request.capability().equals(OakPlankProduction.ID))return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
        return create(id,id,request,caller,observation,allowance,List.of(),true);
    }
    /** Owner-only supply demand. It never becomes an executable method. */
    public Change stageBlueprint(UUID id,CapabilityRequest request,TrustedContext caller,ObservationRef observation,Budgets.Limits allowance) {
        return stageBlueprint(id,request,caller,observation,allowance,0,0);
    }
    public Change stageBlueprint(UUID id,CapabilityRequest request,TrustedContext caller,ObservationRef observation,Budgets.Limits allowance,int instructions,int observations) {
        if(!BlueprintMaterials.valid(request))return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
        if(instructions<0 || instructions>1024 || observations<0 || observations>1024)return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
        return create(id,id,request,caller,observation,allowance,List.of(),true,instructions,observations);
    }
    public Change admitBlueprintChild(UUID id,Guard expected,long shortage,ObservationRef observation,TrustedContext caller) {
        thread();var work=new Work();if(!ready())return reject(unavailableReason(),work);
        var root=controlled(id,caller);
        if(root==null || !policy.controls(root.responsible(),root.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        if(!root.guard().equals(expected) || !BlueprintMaterials.valid(root.request().request()) || !root.children().isEmpty()
                || root.state()!=State.WAITING || root.preparation()==null || root.preparation().method()!=null
                || shortage<1 || shortage>BlueprintMaterials.amount(root.request().request()))return reject(Reason.STALE_OBSERVATION,work);
        try {
            var request=BlueprintMaterials.production(root.request().request(),shortage);
            var checked=RequestValidator.validate(request,caller,observation,capabilities,environment);
            if(checked instanceof RequestValidator.Rejected rejected)return reject(rejected.reason(),work);
            var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            for(var kind:Budgets.Kind.values())maxima.put(kind,Math.max(0,available(id,kind,rows())));
            for(var kind:List.of(Budgets.Kind.REPAIRS,Budgets.Kind.INPUT_BYTES,Budgets.Kind.OUTPUT_BYTES,Budgets.Kind.CANDIDATES,Budgets.Kind.TRIALS))maxima.put(kind,0L);
            UUID childId=UUID.nameUUIDFromBytes(("blueprint-materials:1:"+id).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            var child=fresh(childId,childId,((RequestValidator.Accepted)checked).value(),id,new Budgets.Limits(maxima,root.allowance().deadlineEpochMillis()),List.of());
            var ce=new Edit(child);ce.preparation=new Preparation(null,List.of());ce.state=State.WAITING;ce.reason=Reason.RESOURCE_MISSING;
            child=ce.finish(EventKind.DEPENDENCY,settings.events());var rows=rows();rows.put(childId,child);
            var re=new Edit(root);re.children=List.of(childId);re.dependencies=List.of(childId);re.reason=null;
            rows.put(id,re.finish(EventKind.DEPENDENCY,settings.events()));checkCapacity(rows);checkGraph(id,rows,work);
            return publish(rows,state.allocations(),child,null,work.edges);
        }catch(Limited limited){return reject(limited.reason,work);}
        catch(IllegalArgumentException|ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    /** Current leases are the allocation owner. A past producer receipt is deliberately insufficient. */
    public Change completeBlueprint(UUID id,Guard expected,BlueprintMaterials.Report report,ResourceLeaseService leases,TrustedContext caller) {
        thread();var work=new Work();if(!ready())return reject(unavailableReason(),work);var root=controlled(id,caller);
        if(root==null || !policy.controls(root.responsible(),root.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        if(!root.guard().equals(expected) || !BlueprintMaterials.valid(root.request().request())
                || root.state()!=State.READY && root.state()!=State.WAITING || !dependenciesSucceeded(root,rows(),work)
                || !report.canStage() || !report.ref().equals(BlueprintMaterials.ref(root.request().request()))
                || report.required()!=BlueprintMaterials.amount(root.request().request())
                || report.tick()>leases.currentTick() || leases.currentTick()-report.tick()>10
                || clock.millis()>root.allowance().deadlineEpochMillis())return reject(Reason.STALE_OBSERVATION,work);
        long held=BlueprintMaterials.held(root,leases,true);
        if(held!=report.required())return reject(Reason.RESOURCE_MISSING,work);
        var edit=new Edit(root);edit.state=State.SUCCEEDED;edit.reason=null;var rows=rows();rows.put(id,edit.finish(EventKind.ALLOCATED,settings.events()));
        return publish(rows,state.allocations(),rows.get(id),null,work.edges);
    }
    /** One table-only prerequisite publication; original Jobs owns every child and inherited budget. */
    public Change admitFacilityChild(UUID parent,Guard expected,boolean makeItem,ObservationRef observation,ArtifactRef method,TrustedContext caller) {
        thread();var work=new Work();if(!ready())return reject(unavailableReason(),work);
        try {
            Job root=controlled(parent,caller);
            if(root==null || !policy.controls(root.responsible(),root.origin()))return reject(Reason.AUTHORITY_DENIED,work);
            if(!root.guard().equals(expected) || !FacilityPrerequisites.root(root.request().request())
                    || root.state().terminal() || root.state()==State.INTERRUPTED || root.current()!=null
                    || root.preparation()==null || root.preparation().method()!=null)return reject(Reason.STALE_OBSERVATION,work);
            var rows=rows();
            if(!FacilityPrerequisites.completedChildren(root,rows) || makeItem && !root.children().isEmpty())return reject(Reason.STALE_OBSERVATION,work);
            var request=makeItem?FacilityPrerequisites.item(root.request().request()):FacilityPrerequisites.placement(root.request().request());
            if(makeItem ? method!=null : method==null || !method.capability().equals(CraftingTablePlacement.ID))return reject(Reason.REQUEST_INVALID,work);
            UUID id=UUID.nameUUIDFromBytes(("facility-child:1:"+parent+":"+request.capability().name()).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            if(rows.containsKey(id))return duplicate(rows.get(id),work);
            var checked=RequestValidator.validate(request,root.origin(),observation,capabilities,environment);
            if(checked instanceof RequestValidator.Rejected rejected)return reject(rejected.reason(),work);
            var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            for(var kind:Budgets.Kind.values())maxima.put(kind,Math.max(0,available(parent,kind,rows)));
            for(var kind:List.of(Budgets.Kind.REPAIRS,Budgets.Kind.INPUT_BYTES,Budgets.Kind.OUTPUT_BYTES,Budgets.Kind.CANDIDATES,Budgets.Kind.TRIALS))maxima.put(kind,0L);
            var child=fresh(id,id,((RequestValidator.Accepted)checked).value(),parent,new Budgets.Limits(maxima,root.allowance().deadlineEpochMillis()),List.of());
            var childEdit=new Edit(child);childEdit.preparation=new Preparation(method,List.of());
            childEdit.state=makeItem?State.WAITING:State.READY;childEdit.reason=makeItem?Reason.RESOURCE_MISSING:null;
            child=childEdit.finish(EventKind.DEPENDENCY,settings.events());rows.put(id,child);
            var rootEdit=new Edit(root);var children=new ArrayList<>(root.children());children.add(id);
            rootEdit.children=List.copyOf(children);rootEdit.dependencies=rootEdit.children;rootEdit.state=State.WAITING;rootEdit.reason=null;
            rows.put(parent,rootEdit.finish(EventKind.DEPENDENCY,settings.events()));
            checkCapacity(rows);checkGraph(parent,rows,work);return publish(rows,state.allocations(),child,null,work.edges);
        }catch(Limited limited){return reject(limited.reason,work);}
        catch(IllegalArgumentException|NullPointerException|ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    private Change create(UUID id,UUID submission,CapabilityRequest request,TrustedContext caller,ObservationRef observation,
                          Budgets.Limits allowance,List<UUID> dependencies,boolean staged) {
        return create(id,submission,request,caller,observation,allowance,dependencies,staged,0,0);
    }
    private Change create(UUID id,UUID submission,CapabilityRequest request,TrustedContext caller,ObservationRef observation,
                          Budgets.Limits allowance,List<UUID> dependencies,boolean staged,int initialInstructions,int initialObservations) {
        return create(id,submission,request,caller,observation,allowance,dependencies,staged,initialInstructions,initialObservations,null);
    }
    private Change create(UUID id,UUID submission,CapabilityRequest request,TrustedContext caller,ObservationRef observation,
                          Budgets.Limits allowance,List<UUID> dependencies,boolean staged,int initialInstructions,int initialObservations,ActivityPayload activity) {
        thread(); var work = new Work();
        if (!sameWorld(caller)) return reject(Reason.AUTHORITY_DENIED, work);
        if (request != null && LogisticsInvocation.registered(request.capability()) && logisticsCompletion == null)
            return reject(Reason.UNSUPPORTED_PRIMITIVE, work);
        if (!ready()) return reject(unavailableReason(), work);
        try {
            if (id == null || submission == null || historicalFind(id) != null
                    || state.jobs().stream().anyMatch(j -> j.submissionId().equals(submission))
                    || history!=null && history.submission(submission)!=null)
                return reject(Reason.REQUEST_INVALID, work);
            RequestValidator.Result validation = RequestValidator.validate(request, caller, observation,
                    capabilities, environment);
            if (validation instanceof RequestValidator.Rejected rejected) return reject(rejected.reason(), work);
            if (allowance == null || clock.millis() > allowance.deadlineEpochMillis())
                return reject(Reason.BUDGET_EXHAUSTED, work);
            Job job = fresh(id, submission, ((RequestValidator.Accepted) validation).value(),
                    null, allowance, dependencies);
            if(activity!=null){var edit=new Edit(job);edit.activity=activity;edit.state=State.WAITING;job=edit.finish(EventKind.ACTIVITY_PREPARED,settings.events());}
            if(initialInstructions>0 || initialObservations>0) {
                if(initialInstructions>allowance.maximum(Budgets.Kind.INSTRUCTIONS) || initialObservations>allowance.maximum(Budgets.Kind.OBSERVATIONS))return reject(Reason.BUDGET_EXHAUSTED,work);
                var billed=new Edit(job);billed.usage=Jobs.usage(Map.of(Budgets.Kind.INSTRUCTIONS,(long)initialInstructions,Budgets.Kind.OBSERVATIONS,(long)initialObservations));
                job=billed.finish(EventKind.OBSERVED,settings.events());
            }
            Snapshot base=withHistorical(dependencies);var rows = new LinkedHashMap<UUID,Job>();
            base.jobs().forEach(j->rows.put(j.id(),j));rows.put(id, job);
            checkCapacity(rows);
            checkGraph(job.id(), rows, work);
            job = dependencyState(job, rows, false);
            if(staged) {var edit=new Edit(job);edit.preparation=new Preparation(null,List.of());edit.state=State.WAITING;edit.reason=Reason.RESOURCE_MISSING;job=edit.finish(EventKind.DEPENDENCY,settings.events());}
            rows.put(id, job);
            var failed = new HashSet<UUID>();
            for (UUID dependency : dependencies) if (rows.get(dependency).state() == State.CANCELLED
                    || rows.get(dependency).state() == State.FAILED) failed.add(dependency);
            propagate(rows, failed, work);
            return publish(rows, base.allocations(), rows.get(id), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    /** Opt-in authoritative root. Ordinary create/schema-1/2/3 behavior is unchanged. */
    public Change createActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,Budgets.Limits allowance,int plannedSteps) {
        if(goal==null || !ResourceDelivery.isDelivery(goal.capability()))return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
        try{return create(id,id,goal,caller,observation,allowance,List.of(),false,0,0,ActivityPayload.initial(goal.capability(),plannedSteps));}
        catch(IllegalArgumentException invalid){return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);}
    }
    /** Production admission adds planning data to the same original Job. */
    public Change createProductionActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,
                                           Budgets.Limits allowance,int plannedSteps,Cuboid acquisition) {
        return createProductionActivity(id,goal,caller,observation,allowance,plannedSteps,acquisition,null);
    }
    public Change createProductionActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,
                                           Budgets.Limits allowance,int plannedSteps,Cuboid acquisition,ContainerRef additionalSource) {
        return createProductionActivity(id,goal,caller,observation,allowance,plannedSteps,acquisition,additionalSource,null);
    }
    public Change createProductionActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,
                                           Budgets.Limits allowance,int plannedSteps,Cuboid acquisition,ContainerRef additionalSource,
                                           ActivityPayload.OriginalStock originalStock) {
        return createProductionActivity(id,goal,caller,observation,allowance,plannedSteps,acquisition,additionalSource,originalStock,false,false);
    }
    public Change createProductionActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,
                                           Budgets.Limits allowance,int plannedSteps,Cuboid acquisition,ContainerRef additionalSource,
                                           ActivityPayload.OriginalStock originalStock,boolean observedDestination,boolean groupedOriginalPlanks) {
        return createProductionActivity(id,goal,caller,observation,allowance,plannedSteps,acquisition,additionalSource,
                originalStock,observedDestination,groupedOriginalPlanks,null);
    }
    public Change createProductionActivity(UUID id,CapabilityRequest goal,TrustedContext caller,ObservationRef observation,
                                           Budgets.Limits allowance,int plannedSteps,Cuboid acquisition,ContainerRef additionalSource,
                                           ActivityPayload.OriginalStock originalStock,boolean observedDestination,boolean groupedOriginalPlanks,
                                           ActivityPayload.RegisteredStock registeredStock) {
        if(goal==null || !RecipeProduction.executable(goal.capability()))return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
        try {
            boolean split=originalStock==ActivityPayload.OriginalStock.CONTAINERS_AND_SEPARATE_STICKS;
            if(split && (!goal.capability().equals(WoodenAxeProduction.ID) || additionalSource==null
                    || new ContainerValue(additionalSource).equals(goal.arguments().get("destination"))))
                return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
            if(additionalSource!=null && (!split && (acquisition!=null || WoodenAxeProduction.ID.equals(goal.capability()))
                    || !(goal.arguments().get("source") instanceof ContainerValue source)
                    || !source.value().dimension().equals(additionalSource.dimension()) || source.value().equals(additionalSource)))
                return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
            if(groupedOriginalPlanks && (!goal.capability().equals(BirchPlankProduction.ID)
                    || !(goal.arguments().get("amount") instanceof IntValue amount) || amount.value()<=32
                    || Objects.equals(goal.arguments().get("source"),goal.arguments().get("destination"))))
                return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);
            var payload=ActivityPayload.initial(goal.capability(),plannedSteps)
                    .planning(ActivityPayload.ProductionControl.initial(acquisition,additionalSource,originalStock,observedDestination,groupedOriginalPlanks)
                            .registered(registeredStock));
            return create(id,id,goal,caller,observation,allowance,List.of(),false,0,0,payload);
        } catch(IllegalArgumentException invalid){return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,0);}
    }
    /** No receipt, effect or terminal status occurs in a proposal. The acknowledged Job is preparation authority. */
    public Change prepareActivity(ActivityRuntime.Proposal proposal,TrustedContext caller) {
        return prepareActivity(proposal,caller,null);
    }
    public Change prepareActivity(ActivityRuntime.Proposal proposal,TrustedContext caller,ActivityPayload.ProductionControl production) {
        return prepareActivity(proposal,caller,production,null,null);
    }
    public Change prepareAssistedActivity(ActivityRuntime.Proposal proposal, TrustedContext caller,
                                          ActivityPayload.ProductionControl production, AssistanceRuntimeAdapter.Review review,
                                          Runnable afterWrite) {
        return prepareActivity(proposal,caller,production,Objects.requireNonNull(review),afterWrite);
    }
    private Change prepareActivity(ActivityRuntime.Proposal proposal, TrustedContext caller,
                                   ActivityPayload.ProductionControl production, AssistanceRuntimeAdapter.Review review,
                                   Runnable afterWrite) {
        thread();var work=new Work();Job job=controlled(proposal.root(),caller);
        if(job==null || !policy.controls(job.responsible(),job.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        if(!ready())return reject(unavailableReason(),work);
        if(job.activity()==null)return reject(Reason.REQUEST_INVALID,work);
        if (job.waitingForAssistance() != (review != null)
                || review != null && !AssistanceRuntimeAdapter.allows(job, review, proposal,
                        remainingAllowance(job.id(),caller),clock.millis())) return reject(Reason.STALE_OBSERVATION,work);
        var payload=job.activity();
        var same=payload.steps().stream().filter(s->s.token().equals(proposal.token()) || s.proposal().equals(proposal.id())).findFirst();
        if(same.isPresent())return same.get().token().equals(proposal.token()) && same.get().bodyDigest().equals(proposal.bodyDigest())?duplicate(job,work):reject(Reason.STALE_OBSERVATION,work);
        Change denied=guard(job,proposal.expected(),work);if(denied!=null)return denied;
        if(payload.production()!=null && (!proposal.integrated() || !productionAdvance(payload.production(),production))
                || payload.production()==null && production!=null)return reject(Reason.STALE_OBSERVATION,work);
        if(production!=null && (production.plan()==null || !production.coveredActions().containsKey(proposal.id())
                || production.coveredActions().size()!=payload.production().coveredActions().size()+1))
            return reject(Reason.STALE_OBSERVATION,work);
        if(job.state().terminal() || job.cancellationOutcome()!=null || job.state()==State.CANCELLING)return reject(Reason.CANCELLED,work);
        if(payload.current()!=null || job.current()!=null&&job.current().open() || job.state()==State.INTERRUPTED)
            return reject(Reason.STALE_OBSERVATION,work);
        if(payload.steps().size()>=settings.attempts() || proposal.plannedSteps()<=payload.checkpoints().size())return reject(Reason.STORAGE_LIMIT_REACHED,work);
        try {
            if(clock.millis()>=job.allowance().deadlineEpochMillis() || clock.millis()>=proposal.allowance().deadlineEpochMillis())return reject(Reason.BUDGET_EXHAUSTED,work);
            var exact=new HashMap<>(job.request().request().arguments());exact.put("amount",new IntValue(proposal.quantities().demand()));
            // Never relax the immutable exact root request or the B resolver. This segment is a subset of that root.
            if((proposal.integrated() ? !ActivityRecipeEvidence.permittedInvocation(job,proposal.request(),proposal.goalCredit())
                    : !new CapabilityRequest(job.request().request().capability(),exact).equals(proposal.request()))
                    || !proposal.artifact().capability().equals(proposal.request().capability())
                    || proposal.goalCredit()>((IntValue)job.request().request().arguments().get("amount")).value()-job.fulfilled())
                return reject(Reason.REQUEST_INVALID,work);
            var validation=RequestValidator.validate(proposal.request(),job.origin(),job.request().observation(),capabilities,environment);
            if(validation instanceof RequestValidator.Rejected rejected)return reject(rejected.reason(),work);
            envelope(proposal.allowance(),remainingAllowance(job.id(),caller));
            // The pinned plan can require several separate one-log segments with the same
            // program and region. Their disjoint action tokens and settled checkpoints
            // distinguish them; movement or an unchanged wait alone cannot do so.
            boolean nextAcquisition=production!=null && LogAcquisition.is(proposal.request().capability())
                    && payload.checkpoints().size()==payload.steps().size();
            if(!nextAcquisition) for(var step:payload.steps())
                if(step.signature().equals(proposal.signature()) && step.creditBefore()==job.fulfilled())
                    return reject(Reason.STALE_OBSERVATION,work);
            boolean executable;
            if(proposal.integrated()) {
                var bound=((RequestValidator.Accepted)validation).value();
                if(proposal.choice()!=null)ActivityRecipeEvidence.exactInvocation(job,bound,proposal.choice(),proposal.quantities());
                var current=activityAdapter.validate(job,bound,proposal.choice(),proposal.quantities());
                if(current!=ActivityRuntime.Validation.VALID)
                    return reject(current==ActivityRuntime.Validation.INVALID?Reason.STALE_OBSERVATION:Reason.UNSUPPORTED_PRIMITIVE,work);
                executable=true;
            } else executable=proposal.choice()==null && proposal.quantities().exact()
                    && activityOperations.test(job.request().request().capability(),proposal.quantities().demand());
            var step=new ActivityPayload.Step(UUID.randomUUID(),proposal.id(),proposal.token(),proposal.bodyDigest(),proposal.signature(),job.fulfilled(),
                    proposal.quantities().demand(),proposal.artifact(),proposal.choice(),proposal.quantities(),proposal.allowance(),Math.addExact(job.revision(),1),null,
                    proposal.integrated()?proposal.request():null,proposal.goalCredit());
            var edit=new Edit(job);edit.activity=payload.prepared(step,proposal.plannedSteps(),executable);
            if(production!=null)edit.activity=edit.activity.planning(production);
            if(review!=null)edit.assistance=review.next();
            edit.state=executable?State.READY:State.WAITING;edit.reason=null;
            Job changed=edit.finish(EventKind.ACTIVITY_PREPARED,settings.events());var rows=rows();rows.put(job.id(),changed);
            // Serialization bounds are checked before storage submission; no partially admitted oversized payload.
            StrictJson.object(JobCodec.job(changed));
            return publish(rows,state.allocations(),changed,afterWrite,0);
        }catch(Limited limited){return reject(limited.reason,work);}
        catch(StrictJson.Invalid | IllegalArgumentException | NullPointerException | ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    public Change waitForAssistance(UUID id,Guard expected,TrustedContext caller,AssistanceRuntimeAdapter.Wait wait,Runnable delivered) {
        return publishAssistance(id,expected,caller,EventKind.ASSISTANCE_WAITING,delivered,job ->
                AssistanceRuntimeAdapter.canInstall(job,wait,clock.millis()) ? wait : null);
    }

    public Change recordAssistanceObservation(UUID id,Guard expected,TrustedContext caller,AssistanceRuntimeAdapter.Review review,Runnable delivered) {
        return publishAssistance(id,expected,caller,EventKind.ASSISTANCE_REOBSERVED,delivered,job ->
                AssistanceRuntimeAdapter.allows(job,review,null,remainingAllowance(id,caller),clock.millis()) ? review.next() : null);
    }

    public Change restoreAssistance(UUID id,Guard expected,TrustedContext caller,AssistanceRuntimeAdapter.Source source) {
        return publishAssistance(id,expected,caller,EventKind.RESTORED,null,job ->
                AssistanceRuntimeAdapter.restore(job,source,clock.millis()));
    }

    private Change publishAssistance(UUID id,Guard expected,TrustedContext caller,EventKind event,Runnable afterWrite,
                                     java.util.function.Function<Job,AssistanceRuntimeAdapter.Wait> checked) {
        thread();
        var work = new Work();
        var job = controlled(id,caller);
        if(job==null || !job.origin().equals(caller) || !policy.controls(job.responsible(),caller))
            return reject(Reason.AUTHORITY_DENIED,work);
        var denied = guard(job,expected,work);
        if(denied!=null)return denied;
        if(!ready())return reject(unavailableReason(),work);
        try {
            var accepted = checked.apply(job);
            if(accepted==null)return reject(Reason.STALE_OBSERVATION,work);
            var edit = new Edit(job);
            edit.assistance = accepted;
            edit.generation = accepted.dialogue().activity().generation();
            edit.reason = Reason.RESOURCE_MISSING;
            var changed = edit.finish(event,settings.events());
            StrictJson.object(JobCodec.job(changed));
            var rows = rows();
            rows.put(job.id(),changed);
            return publish(rows,state.allocations(),changed,afterWrite,work.edges);
        } catch (StrictJson.Invalid | IllegalArgumentException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID,work);
        }
    }

    /** Durably remembers a bounded no-progress decision without granting any execution. */
    public Change recordActivityPlanning(UUID id,Guard expected,TrustedContext caller,ActivityPayload.ProductionControl production) {
        thread();
        var work=new Work();
        Job job=controlled(id,caller);
        if(job==null || !policy.controls(job.responsible(),job.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        Change denied=guard(job,expected,work);if(denied!=null)return denied;
        if(job.activity()==null || job.activity().current()!=null || job.state().terminal() || job.waitingForAssistance()
                || job.current()!=null && job.current().open() || job.cancellationOutcome()!=null
                || !productionAdvance(job.activity().production(),production)
                || !Objects.equals(job.activity().production().plan(),production.plan())
                || !job.activity().production().coveredActions().equals(production.coveredActions()))return reject(Reason.STALE_OBSERVATION,work);
        try {
            var edit=new Edit(job);
            edit.activity=job.activity().planning(production);
            edit.state=State.WAITING;
            Job changed=edit.finish(EventKind.ACTIVITY_PLAN_CHECKED,settings.events());
            var rows=rows();rows.put(id,changed);
            return publish(rows,state.allocations(),changed,null,work.edges);
        } catch(IllegalArgumentException | ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    private static boolean productionAdvance(ActivityPayload.ProductionControl previous,ActivityPayload.ProductionControl next) {
        return previous!=null && next!=null && next.decisions()==previous.decisions()+1
                && Objects.equals(previous.acquisition(),next.acquisition())
                && Objects.equals(previous.additionalSource(),next.additionalSource())
                && previous.originalStock()==next.originalStock()
                && previous.observedDestination()==next.observedDestination()
                && previous.groupedOriginalPlanks()==next.groupedOriginalPlanks()
                && (previous.plan()==null || previous.plan().equals(next.plan()))
                && next.coveredActions().entrySet().containsAll(previous.coveredActions().entrySet());
    }
    public Change transition(UUID id, Guard guard, State target, Reason reason, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        if (!Jobs.legal(job.state(), target) || job.current() != null && job.current().open())
            return reject(Reason.REQUEST_INVALID, work);
        // Completion, assignment and observed termination require their dedicated operations.
        if (target != State.WAITING && target != State.READY && target != State.FAILED && target != State.INTERRUPTED)
            return reject(Reason.REQUEST_INVALID, work);
        try {
            if (job.waitingForAssistance() && target != State.FAILED) return reject(Reason.STALE_OBSERVATION,work);
            if (target == State.READY && (!dependenciesSucceeded(job, rows(), work)
                    || clock.millis() > job.allowance().deadlineEpochMillis()))
                return reject(Reason.BUDGET_EXHAUSTED, work);
            if (target == State.FAILED && reason == null || target == State.INTERRUPTED && reason != Reason.INTERRUPTED)
                return reject(Reason.REQUEST_INVALID, work);
            var edit = new Edit(job); edit.state = target; edit.reason = target == State.READY ? null : reason;
            Job changed = edit.finish(EventKind.TRANSITIONED, settings.events());
            var rows = rows(); rows.put(id, changed); propagate(rows, Set.of(id), work);
            return publish(rows, state.allocations(), rows.get(id), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (ArithmeticException overflow) { return reject(Reason.BUDGET_EXHAUSTED, work); }
    }
    public Change addDependency(UUID id, Guard guard, UUID dependency, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        if (job.state() != State.READY && job.state() != State.WAITING)
            return reject(Reason.REQUEST_INVALID, work);
        try {
            Job needed = find(dependency);
            if (needed == null || !needed.origin().equals(job.origin())) return reject(Reason.AUTHORITY_DENIED, work);
            if (job.dependencies().contains(dependency)) return duplicate(job, work);
            if (job.dependencies().size() >= settings.children()) return reject(Reason.STORAGE_LIMIT_REACHED, work);
            var edit = new Edit(job); var deps = new ArrayList<>(job.dependencies()); deps.add(dependency);
            edit.dependencies = deps;
            Job changed = edit.finish(EventKind.DEPENDENCY, settings.events());
            var rows = rows(); rows.put(id, changed);
            checkGraph(id, rows, work); changed = dependencyState(changed, rows, false); rows.put(id, changed);
            propagate(rows, Set.of(dependency), work);
            return publish(rows, state.allocations(), rows.get(id), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | ArithmeticException invalid) { return reject(Reason.REQUEST_INVALID, work); }
    }
    public Change addChildren(UUID id, Guard guard, List<Child> children, TrustedContext caller) {
        thread(); var work = new Work(); Job parent = controlled(id, caller);
        if (parent == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(parent, guard, work); if (denied != null) return denied;
        if (parent.state() != State.READY && parent.state() != State.WAITING)
            return reject(Reason.REQUEST_INVALID, work);
        try {
            if (children == null || children.isEmpty() || parent.children().size() + children.size() > settings.children()
                    || parent.dependencies().size() + children.size() > settings.children())
                return reject(Reason.STORAGE_LIMIT_REACHED, work);
            var rows = rows(); var ids = new ArrayList<>(parent.children()); var deps = new ArrayList<>(parent.dependencies());
            var admitted = new ArrayList<Job>();
            for (Child child : children) {
                if (child.id() == null || rows.containsKey(child.id())) return reject(Reason.REQUEST_INVALID, work);
                var validation = RequestValidator.validate(child.request(), parent.origin(), child.observation(),
                        capabilities, environment);
                if (validation instanceof RequestValidator.Rejected rejected) return reject(rejected.reason(), work);
                envelope(child.allowance(), parent.allowance());
                for (Budgets.Kind kind : Budgets.Kind.values())
                    if (child.allowance().maximum(kind) > available(parent.id(), kind, rows))
                        throw new Limited(Reason.BUDGET_EXHAUSTED);
                Job job = fresh(child.id(), child.id(), ((RequestValidator.Accepted)validation).value(),
                        parent.id(), child.allowance(), child.dependencies());
                rows.put(job.id(), job); admitted.add(job); ids.add(job.id()); deps.add(job.id());
            }
            var edit = new Edit(parent); edit.children = ids; edit.dependencies = deps;
            edit.state = State.WAITING; edit.reason = null;
            Job changed = edit.finish(EventKind.DEPENDENCY, settings.events()); rows.put(id, changed);
            checkCapacity(rows); checkGraph(id, rows, work);
            for (Job child : admitted) rows.put(child.id(), dependencyState(child, rows, false));
            return publish(rows, state.allocations(), changed, null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    /** IMP-019: one repeat-safe atomic child/dependency publication; Jobs remains the sole work owner. */
    public Change admitPlan(Plan.Validated plan, TrustedContext caller) {
        thread(); var work=new Work(); Job parent=controlled(plan.context().parent(),caller);
        if(parent==null || !policy.controls(parent.responsible(),parent.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        if(!ready())return reject(unavailableReason(),work);
        if(parent.state()==State.CANCELLED || parent.state()==State.CANCELLING || parent.state()==State.FAILED)
            return reject(Reason.CANCELLED,work);
        if(!parent.request().equals(plan.context().goal()) || !PlanningGoals.valid(parent.request().request()))
            return reject(Reason.STALE_OBSERVATION,work);
        var children=plan.children(); var expected=children.stream().map(Child::id).toList();
        if(!parent.children().isEmpty()) {
            boolean same=new HashSet<>(parent.children()).equals(new HashSet<>(expected));
            for(var child:children) {
                Job old=find(child.id());
                same &= old!=null && old.parent().equals(parent.id()) && old.request().request().equals(child.request())
                        && old.origin().equals(parent.origin()) && old.dependencies().equals(child.dependencies());
            }
            return same?duplicate(parent,work):reject(Reason.STALE_OBSERVATION,work);
        }
        if(!parent.guard().equals(plan.context().guard()) || !parent.dependencies().isEmpty())return reject(Reason.STALE_OBSERVATION,work);
        if(!PlanningGoals.covers(parent.request().request(),children.stream().map(Child::request).toList()))return reject(Reason.REQUEST_INVALID,work);
        return addChildren(parent.id(),parent.guard(),children,caller);
    }
    /** IMP-018: charge real disposable expansion through the existing durable usage owner. */
    public Change chargePrerequisiteWork(List<Prerequisites.Need> needs, int instructions, TrustedContext caller) {
        thread(); var work = new Work();
        if (!ready()) return reject(unavailableReason(), work);
        try {
            var rows = rows(); preparation(rows, needs, instructions, caller, work);
            if (instructions == 0) return duplicate(rows.get(needs.getFirst().demand()), work);
            return publish(rows, state.allocations(), rows.get(needs.getFirst().demand()), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    /**
     * IMP-018 compound admission. Uses schema-1 jobs/edges/usage only. Current
     * observation references are supplied by the runtime's revalidation adapter;
     * request, scope, quantity, graph, generations and allowance are checked here.
     */
    public Change admitPrerequisites(Prerequisites.Proposal proposal, Map<UUID, ObservationRef> observations,
                                    int instructions, TrustedContext caller) {
        thread(); var work = new Work();
        if (proposal == null || !proposal.accepted()) return reject(Reason.REQUEST_INVALID, work);
        if (!ready()) return reject(unavailableReason(), work);
        if(proposal.needs().stream().anyMatch(ResourceComposition::make))return admitResourcePrerequisites(proposal,observations,instructions,caller);
        try {
            var roots = new LinkedHashMap<UUID, Job>();
            for (var need : proposal.needs()) {
                Job root = controlled(need.demand(), caller);
                if (root == null) return reject(Reason.AUTHORITY_DENIED, work);
                if (!policy.controls(root.responsible(), root.origin())) return reject(Reason.AUTHORITY_DENIED, work);
                if (!root.request().equals(need.bound())) return reject(Reason.STALE_OBSERVATION, work);
                if (root.state() == State.CANCELLED || root.state() == State.CANCELLING || root.state() == State.FAILED)
                    return reject(Reason.INTERRUPTED, work);
                roots.put(root.id(), root);
            }
            if (roots.isEmpty() || roots.size() > 8 || proposal.nodes().size() > 16
                    || observations.size() != proposal.nodes().size()) return reject(Reason.REQUEST_INVALID, work);
            var expected = new HashMap<UUID, LinkedHashSet<UUID>>();
            roots.keySet().forEach(id -> expected.put(id, new LinkedHashSet<>()));
            for (var node : proposal.nodes()) {
                Job root = roots.get(node.owner());
                if (root == null || !node.item().equals("minecraft:wheat")
                        || !node.production().equals(Prerequisites.Production.cropDelivery())
                        || !node.request().context().equals(root.origin())
                        || !sameBindings(root.request(), node.request())
                        || !(node.request().request().arguments().get("amount") instanceof IntValue amount)
                        || amount.value() != node.output()) return reject(Reason.UNSUPPORTED_PRIMITIVE, work);
                if (observations.get(node.id()) == null) return reject(Reason.STALE_OBSERVATION, work);
                expected.get(root.id()).add(node.id());
            }
            for (var allocation : proposal.allocations()) if (roots.containsKey(allocation.demand())) {
                if (allocation.policy() != Prerequisites.AllocationPolicy.ATTRIBUTABLE_WHEAT)
                    return reject(Reason.UNSUPPORTED_PRIMITIVE, work);
                expected.get(allocation.demand()).add(allocation.producer());
            }
            boolean duplicate = !proposal.nodes().isEmpty();
            for (var node : proposal.nodes()) {
                Job existing = find(node.id());
                if (existing == null) { duplicate = false; continue; }
                if (!existing.request().request().equals(node.request().request())
                        || !existing.origin().equals(node.request().context())
                        || !Objects.equals(existing.parent(), node.owner())
                        || !existing.dependencies().equals(node.dependencies())) return reject(Reason.STALE_OBSERVATION, work);
            }
            for (var entry : expected.entrySet()) if (!roots.get(entry.getKey()).dependencies().containsAll(entry.getValue())) duplicate = false;
            if (duplicate) return duplicate(roots.values().iterator().next(), work);
            // A changed proposal must not manufacture another producer for already-linked equivalent work.
            for (var root : roots.values()) {
                var linked = new LinkedHashSet<>(root.children()); linked.addAll(root.dependencies());
                for (UUID producer : linked) {
                    Job existing = find(producer);
                    for (var node : proposal.nodes()) if (!node.id().equals(producer)
                            && existing.origin().equals(node.request().context())
                            && sameBindings(existing.request(), node.request()))
                        return reject(Reason.STALE_OBSERVATION, work);
                }
            }
            var rows = rows(); preparation(rows, proposal.needs(), instructions, caller, work);
            for (var node : proposal.nodes()) {
                if (rows.containsKey(node.id())) return reject(Reason.STALE_OBSERVATION, work);
                Job root = rows.get(node.owner());
                var validation = RequestValidator.validate(node.request().request(), root.origin(), observations.get(node.id()),
                        capabilities, environment);
                if (validation instanceof RequestValidator.Rejected rejected) return reject(rejected.reason(), work);
                var maxima = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class);
                for (Budgets.Kind kind : Budgets.Kind.values()) maxima.put(kind, Math.max(0, available(root.id(), kind, rows)));
                // CALLS also meters primitive invocation. Zero byte/repair/trial allowances prohibit inference.
                for (Budgets.Kind kind : List.of(Budgets.Kind.REPAIRS, Budgets.Kind.INPUT_BYTES,
                        Budgets.Kind.OUTPUT_BYTES, Budgets.Kind.CANDIDATES, Budgets.Kind.TRIALS)) maxima.put(kind, 0L);
                var allowance = new Budgets.Limits(maxima, root.allowance().deadlineEpochMillis());
                rows.put(node.id(), fresh(node.id(), node.id(), ((RequestValidator.Accepted)validation).value(),
                        root.id(), allowance, node.dependencies()));
            }
            for (var root : roots.values()) {
                var edit = new Edit(rows.get(root.id()));
                var children = new ArrayList<>(edit.children);
                for (var node : proposal.nodes()) if (node.owner().equals(root.id())) children.add(node.id());
                var dependencies = new LinkedHashSet<>(edit.dependencies); dependencies.addAll(expected.get(root.id()));
                if (children.size() > settings.children() || dependencies.size() > settings.children())
                    return reject(Reason.STORAGE_LIMIT_REACHED, work);
                edit.children = children; edit.dependencies = List.copyOf(dependencies);
                if (!expected.get(root.id()).isEmpty()) { edit.state = State.WAITING; edit.reason = null; }
                rows.put(root.id(), edit.finish(EventKind.DEPENDENCY, settings.events()));
            }
            checkCapacity(rows);
            for (var root : roots.values()) checkGraph(root.id(), rows, work);
            for (var node : proposal.nodes()) rows.put(node.id(), dependencyState(rows.get(node.id()), rows, false));
            return publish(rows, state.allocations(), rows.get(proposal.needs().getFirst().demand()), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    private Change admitResourcePrerequisites(Prerequisites.Proposal proposal,Map<UUID,ObservationRef> observations,int instructions,TrustedContext caller) {
        var work=new Work();
        try {
            if(proposal.needs().size()!=1 || !ResourceComposition.make(proposal.needs().getFirst())
                    || proposal.nodes().isEmpty() || proposal.nodes().size()>4 || observations.size()!=proposal.nodes().size())return reject(Reason.REQUEST_INVALID,work);
            var need=proposal.needs().getFirst();Job root=controlled(need.demand(),caller);
            if(root==null || !policy.controls(root.responsible(),root.origin()))return reject(Reason.AUTHORITY_DENIED,work);
            if(!root.request().equals(need.bound()) || root.state().terminal() || root.state()==State.INTERRUPTED)return reject(Reason.STALE_OBSERVATION,work);
            var nodes=new HashMap<UUID,Prerequisites.Node>();
            for(var node:proposal.nodes()) {
                if(!node.owner().equals(root.id()) || !ResourceComposition.registered(node.production())
                        || !node.production().output().equals(node.item()) || !node.request().context().equals(root.origin())
                        || !ResourceComposition.project(need,node.production().capability(),node.output()).equals(node.request().request())
                        || !node.method().capability().equals(node.production().capability()) || observations.get(node.id())==null
                        || nodes.put(node.id(),node)!=null)return reject(Reason.REQUEST_INVALID,work);
            }
            var rootNode=nodes.get(root.id());
            if(rootNode==null || !rootNode.request().request().equals(root.request().request()))return reject(Reason.REQUEST_INVALID,work);
            var preparations=new HashMap<UUID,Preparation>();
            for(var node:proposal.nodes()) {
                var materials=new ArrayList<MaterialIntent>();
                for(var allocation:proposal.allocations())if(allocation.demand().equals(node.id())) {
                    var producer=nodes.get(allocation.producer());
                    if(producer==null || allocation.policy()!=Prerequisites.AllocationPolicy.MATERIAL_ONLY
                            || !node.dependencies().contains(producer.id())
                            || allocation.quantity()>ResourceComposition.inputQuantity(node.request().request(),producer.item()))return reject(Reason.REQUEST_INVALID,work);
                    materials.add(new MaterialIntent(producer.id(),producer.item(),allocation.quantity()));
                }
                preparations.put(node.id(),new Preparation(node.method(),materials));
            }
            if(root.preparation()!=null && root.preparation().method()!=null) {
                for(var node:proposal.nodes()) {
                    var old=find(node.id());
                    if(old==null || !old.request().request().equals(node.request().request()) || !old.preparation().equals(preparations.get(node.id())))return reject(Reason.STALE_OBSERVATION,work);
                }
                return duplicate(root,work);
            }
            if(!FacilityPrerequisites.completedChildren(root,rows()))return reject(Reason.STALE_OBSERVATION,work);
            var rows=rows();preparation(rows,proposal.needs(),instructions,caller,work);
            for(var node:proposal.nodes())if(!node.id().equals(root.id())) {
                if(rows.containsKey(node.id()))return reject(Reason.STALE_OBSERVATION,work);
                var validation=RequestValidator.validate(node.request().request(),root.origin(),observations.get(node.id()),capabilities,environment);
                if(validation instanceof RequestValidator.Rejected rejected)return reject(rejected.reason(),work);
                var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
                for(var kind:Budgets.Kind.values())maxima.put(kind,Math.max(0,available(root.id(),kind,rows)));
                for(var kind:List.of(Budgets.Kind.REPAIRS,Budgets.Kind.INPUT_BYTES,Budgets.Kind.OUTPUT_BYTES,Budgets.Kind.CANDIDATES,Budgets.Kind.TRIALS))maxima.put(kind,0L);
                var child=fresh(node.id(),node.id(),((RequestValidator.Accepted)validation).value(),root.id(),new Budgets.Limits(maxima,root.allowance().deadlineEpochMillis()),node.dependencies());
                var edit=new Edit(child);edit.preparation=preparations.get(node.id());rows.put(node.id(),edit.finish(EventKind.PINNED,settings.events()));
            }
            var edit=new Edit(rows.get(root.id()));edit.preparation=preparations.get(root.id());
            var allChildren=new ArrayList<>(root.children());allChildren.addAll(proposal.nodes().stream().map(Prerequisites.Node::id).filter(id->!id.equals(root.id())).toList());
            edit.children=List.copyOf(allChildren);
            // Existing Jobs requires all owned children to be dependencies; this also retains parent accounting.
            edit.dependencies=edit.children;edit.state=edit.dependencies.isEmpty()?State.READY:State.WAITING;edit.reason=null;
            rows.put(root.id(),edit.finish(EventKind.DEPENDENCY,settings.events()));
            checkCapacity(rows);checkGraph(root.id(),rows,work);
            for(var node:proposal.nodes())rows.put(node.id(),dependencyState(rows.get(node.id()),rows,false));
            return publish(rows,state.allocations(),rows.get(root.id()),null,work.edges);
        } catch(Limited limited){return reject(limited.reason,work);}
        catch(IllegalArgumentException|NullPointerException|ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    public boolean materialReady(Job job) {
        if(job.activity()!=null && (job.activity().current()==null || job.activity().blocker()!=ActivityPayload.Blocker.NONE))return false;
        thread();var p=job.preparation();if(p==null)return true;if(p.method()==null)return false;
        for(var intent:p.materials()) {
            long allocated=state.allocations().stream().filter(a->a.material() && a.demand().equals(job.id()) && a.producer().equals(intent.producer()) && a.item().equals(intent.item()))
                    .mapToLong(Allocation::quantity).reduce(0,Math::addExact);
            if(allocated!=intent.quantity())return false;
        }
        return true;
    }
    /** Receipt lineage + current stock proof. Neither alone creates an input entitlement. */
    public Change allocateMaterial(Allocation allocation,Guard guard,Prerequisites.Supply stock,long currentTick,TrustedContext caller) {
        thread();var work=new Work();Change replay=allocationReplay(allocation,caller,work);if(replay!=null)return replay;
        Job demand=controlled(allocation.demand(),caller),producer=controlled(allocation.producer(),caller);
        if(demand==null||producer==null||!producer.origin().equals(demand.origin()))return reject(Reason.AUTHORITY_DENIED,work);
        var denied=guard(demand,guard,work);if(denied!=null)return denied;
        if(!allocation.material() || demand.state()!=State.READY || producer.state()!=State.SUCCEEDED)return reject(Reason.REQUEST_INVALID,work);
        if(stock.reason()==Reason.AUTHORITY_DENIED)return reject(Reason.AUTHORITY_DENIED,work);
        if(stock.reason()!=null)return reject(stock.reason(),work);
        if(!stock.item().equals(allocation.item()) || stock.status()!=ObservationStatus.PRESENT || stock.tick()>currentTick
                || currentTick-stock.tick()>10 || stock.available()<allocation.quantity())return reject(Reason.STALE_OBSERVATION,work);
        try {
            var allocations=new ArrayList<>(state.allocations());allocations.add(allocation);
            validateMaterialAllocation(allocation,new Snapshot(state.worldId(),state.revision(),state.jobs(),allocations));
            var rows=rows();rows.put(demand.id(),new Edit(demand).finish(EventKind.ALLOCATED,settings.events()));
            return publish(rows,allocations,rows.get(demand.id()),null,work.edges);
        } catch(IllegalArgumentException|ArithmeticException invalid){return reject(Reason.REQUEST_INVALID,work);}
    }
    private static void validateMaterialAllocation(Allocation allocation,Snapshot snapshot) {
        Job producer=snapshot.jobs().stream().filter(j->j.id().equals(allocation.producer())).findFirst().orElseThrow();
        Job demand=snapshot.jobs().stream().filter(j->j.id().equals(allocation.demand())).findFirst().orElseThrow();
        var preparation=demand.preparation();
        if(!allocation.material() || preparation==null || !producer.origin().equals(demand.origin()) || !demand.dependencies().contains(producer.id()))throw new IllegalArgumentException("Material owner linkage");
        var intent=preparation.materials().stream().filter(m->m.producer().equals(producer.id())&&m.item().equals(allocation.item())).findFirst().orElseThrow();
        Attempt attempt=producer.attempts().stream().filter(a->a.id().equals(allocation.attempt())).findFirst().orElseThrow();
        var receipt=attempt.resourceReceipts().stream().filter(r->r.receiptId().equals(allocation.receipt())).findFirst().orElseThrow();
        if(attempt.open() || receipt.stage()!=ResourceDelivery.Stage.DEPOSIT || !receipt.item().equals(ResourceComposition.item(allocation.item()))
                || !(demand.request().request().arguments().get("source") instanceof ContainerValue source)
                || !source.value().equals(receipt.destination()) || ResourceComposition.inputQuantity(demand.request().request(),allocation.item())<intent.quantity())throw new IllegalArgumentException("Material receipt/source");
        long pair=0,receiptUse=0;
        for(var a:snapshot.allocations()) {
            if(a.receipt().equals(receipt.receiptId()))receiptUse=Math.addExact(receiptUse,a.quantity());
            if(a.material()&&a.demand().equals(demand.id())&&a.producer().equals(producer.id())&&a.item().equals(allocation.item()))pair=Math.addExact(pair,a.quantity());
        }
        if(pair>intent.quantity() || receiptUse>receipt.quantity() || batchQuantity(attempt,receipt.runId(),receipt.batchId())<receipt.quantity())throw new IllegalArgumentException("Material overspend");
    }
    private void preparation(Map<UUID, Job> rows, List<Prerequisites.Need> needs, int instructions,
                             TrustedContext caller, Work work) {
        if (needs == null || needs.isEmpty() || needs.size() > 8 || instructions < 0 || instructions > 512
                || needs.stream().map(Prerequisites.Need::demand).distinct().count() != needs.size())
            throw new Limited(Reason.REQUEST_INVALID);
        var charged = new LinkedHashSet<UUID>();
        for (var need : needs) {
            Job root = controlled(need.demand(), caller);
            if (root == null) throw new Limited(Reason.AUTHORITY_DENIED);
            if (!policy.controls(root.responsible(), root.origin())) throw new Limited(Reason.AUTHORITY_DENIED);
            if ((root.state() != State.READY && root.state() != State.WAITING)
                    || root.current() != null && root.current().open()) throw new Limited(Reason.INTERRUPTED);
            if (!root.guard().equals(need.guard()) || !root.request().equals(need.bound()))
                throw new Limited(Reason.STALE_OBSERVATION);
            if (clock.millis() > root.allowance().deadlineEpochMillis()) throw new Limited(Reason.BUDGET_EXHAUSTED);
            for (var ancestor : ancestors(root.id(), rows)) charged.add(ancestor.id());
        }
        for (UUID id : charged) {
            if (instructions > available(id, Budgets.Kind.INSTRUCTIONS, rows)) throw new Limited(Reason.BUDGET_EXHAUSTED);
            var edit = new Edit(rows.get(id)); var usage = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class);
            usage.putAll(edit.usage); usage.merge(Budgets.Kind.INSTRUCTIONS, (long)instructions, Math::addExact);
            edit.usage = usage; rows.put(id, edit.finish(EventKind.OBSERVED, settings.events()));
        }
    }
    /** Explicit worker input; null artifact reserves preparation, not executable authority. */
    public Change assign(UUID id, Guard guard, UUID attemptId, ActorRef worker, ArtifactRef artifact,
                         List<ArtifactRef> pinned, Budgets.Limits allowance, TrustedContext caller) {
        return assign(id,guard,attemptId,worker,artifact,pinned,allowance,null,caller);
    }
    /** The trusted dispatcher captures its original tick window before acknowledging an integrated assignment. */
    public Change assign(UUID id, Guard guard, UUID attemptId, ActorRef worker, ArtifactRef artifact,
                         List<ArtifactRef> pinned, Budgets.Limits allowance,Long assignmentExpiresTick, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        if(history!=null && history.attemptOwner(attemptId)!=null)return reject(Reason.REQUEST_INVALID,work);
        try {
            var invocation = LogisticsInvocation.of(job.request().request());
            if (invocation != null && (artifact != null || !job.attempts().isEmpty() || !worker.equals(job.responsible())
                    || invocation.recipient() != null && !policy.controls(invocation.recipient(), job.origin())))
                return reject(Reason.AUTHORITY_DENIED, work);
            if (Procedure.is(job.request().request().capability()) && (job.effects() != 0
                    || !job.responsible().equals(worker))) return reject(Reason.REQUEST_INVALID, work);
            if (!materialReady(job) || !ResourceDelivery.isDelivery(job.request().request().capability()) && invocation == null
                    || (job.state() != State.READY && !(job.state() == State.WAITING && artifact == null))
                    || job.current() != null && job.current().open()
                    || !dependenciesSucceeded(job, rows(), work))
                return reject(Reason.REQUEST_INVALID, work);
            if ((job.request().request().heldTable() && !worker.equals(job.responsible()))
                    || !policy.controls(worker, job.origin()) || !assignmentPolicy(job,worker))
                return reject(Reason.AUTHORITY_DENIED, work);
            if (job.attempts().size() == settings.attempts()) return reject(Reason.STORAGE_LIMIT_REACHED, work);
            for (Job other : state.jobs()) for (Attempt a : other.attempts())
                if (a.id().equals(attemptId) || a.open() && (usesActor(a, worker.entityId())
                        || invocation != null && invocation.recipient() != null && usesActor(a, invocation.recipient().entityId())))
                    return reject(Reason.ACTOR_UNAVAILABLE, work);
            envelope(allowance, job.allowance());
            if (clock.millis() > allowance.deadlineEpochMillis()) return reject(Reason.BUDGET_EXHAUSTED, work);
            for (Job ancestor : ancestors(job.id(), rows()))
                for (Budgets.Kind kind : Budgets.Kind.values())
                    if (allowance.maximum(kind) > available(ancestor.id(), kind, rows()))
                        return reject(Reason.BUDGET_EXHAUSTED, work);
            if(job.activity()!=null) {
                var step=job.activity().current();
                if(step==null || step.attempt()!=null || !step.integrated() && (step.choice()!=null || !step.quantities().exact()
                        || !activityOperations.test(job.request().request().capability(),step.quantity()))
                        || !job.responsible().equals(worker) || !Objects.equals(artifact,step.artifact())
                        || job.activity().blocker()!=ActivityPayload.Blocker.NONE)return reject(Reason.REQUEST_INVALID,work);
                envelope(allowance,step.allowance());
            }
            if(assignmentExpiresTick!=null && (assignmentExpiresTick<1 || job.activity()==null
                    || job.activity().production()==null || !job.activity().current().integrated()))
                return reject(Reason.REQUEST_INVALID,work);
            ValidatedRequest bound = remainingRequest(job, worker);
            var validated = RequestValidator.validate(bound.request(), job.origin(), bound.observation(), capabilities, environment);
            if (validated instanceof RequestValidator.Rejected rejected) return reject(rejected.reason(), work);
            if(job.activity()!=null && job.activity().current().integrated()) {
                var step=job.activity().current();
                if(activityAdapter.validate(job,bound,step.choice(),step.quantities())!=ActivityRuntime.Validation.VALID)
                    return reject(Reason.STALE_OBSERVATION,work);
            }
            if (artifact != null && (!artifact.capability().equals(bound.request().capability())
                    || job.preparation()!=null && !artifact.equals(job.preparation().method())))
                return reject(Reason.REQUEST_INVALID, work);
            var references = artifact == null ? List.<ExecutionReference>of()
                    : List.of(new ExecutionReference(attemptId, artifact, pinned));
            long generation = Math.addExact(job.generation(), 1);
            var attempt = new Attempt(attemptId, generation, worker, bound, allowance, references,
                    Map.of(), List.of(), 0, 0, null, false, 0);
            var edit = new Edit(job); edit.generation = generation; edit.state = State.ACTIVE; edit.reason = null;
            var attempts = new ArrayList<>(job.attempts()); attempts.add(attempt); edit.attempts = attempts;
            if(job.activity()!=null)edit.activity=job.activity().assigned(attemptId,assignmentExpiresTick);
            Job changed = edit.finish(EventKind.ASSIGNED, settings.events()); var rows = rows(); rows.put(id, changed);
            return publish(rows, state.allocations(), changed, null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.BUDGET_EXHAUSTED, work);
        }
    }
    public Change pin(UUID id, Guard guard, ExecutionReference reference, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        if(history!=null && history.executionOwner(reference.runId())!=null
                && !history.executionOwner(reference.runId()).equals(id))return reject(Reason.REQUEST_INVALID,work);
        Attempt a = job.current();
        if (job.state() != State.ACTIVE || a == null || !a.open()) return reject(Reason.REQUEST_INVALID, work);
        if (!reference.artifact().capability().equals(a.bound().request().capability())
                || job.activity()!=null && job.activity().current().exactChoice())
            return reject(Reason.REQUEST_INVALID, work);
        var same = a.executions().stream().filter(r -> r.runId().equals(reference.runId())).findFirst();
        if (same.isPresent()) return same.get().equals(reference) ? duplicate(job, work)
                : reject(Reason.REQUEST_INVALID, work);
        if (Procedure.is(a.bound().request().capability()) && !a.executions().isEmpty())
            return reject(Reason.REQUEST_INVALID, work);
        if (a.executions().size() == 8) return reject(Reason.STORAGE_LIMIT_REACHED, work);
        var refs = new ArrayList<>(a.executions()); refs.add(reference);
        Attempt next = attempt(a, refs, a.usage(), a.receipts(), a.effects(), a.credited(),
                a.terminal(), a.uncertain(), a.cancellationDeliveries());
        return replaceAttempt(job, next, EventKind.PINNED, state.allocations(), work, null);
    }
    /** Non-execution preparation work is still charged to every original parent. */
    public Change charge(UUID id, Guard guard, Map<Budgets.Kind, Long> delta, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        try {
            delta = Jobs.usage(delta); var rows = rows();
            for (Job ancestor : ancestors(id, rows))
                for (var entry : delta.entrySet())
                    if (clock.millis() > ancestor.allowance().deadlineEpochMillis()
                            || entry.getValue() > available(ancestor.id(), entry.getKey(), rows))
                        return reject(Reason.BUDGET_EXHAUSTED, work);
            if (delta.isEmpty()) return duplicate(job, work);
            debit(rows, id, delta, EventKind.OBSERVED);
            return publish(rows, state.allocations(), rows.get(id), null, work.edges);
        } catch (IllegalArgumentException | ArithmeticException invalid) { return reject(Reason.BUDGET_EXHAUSTED, work); }
    }
    public Change recordExecutionResult(UUID id, Guard guard, Report report, TrustedContext caller) {
        return observe(id, guard, report, caller, false, false);
    }
    /** Certain owner observations are required; inventory totals cannot supply this report. */
    public Change reconcile(UUID id, Guard guard, Report report, boolean completeStoppedObservation,
                            TrustedContext caller) {
        return observe(id, guard, report, caller, true, completeStoppedObservation);
    }
    /** Typed host evidence for the original stopped attempt; legacy boolean API remains compatible. */
    public Change reconcileStopped(UUID id, Guard guard, StoppedEvidence evidence, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        if (recoveryAuthority == null || !recoveryAuthority.authentic(evidence))
            return reject(Reason.STALE_OBSERVATION, work);
        var context = evidence.context(); var observation = evidence.observation();
        var current = job.current();
        if (current == null || !context.world().equals(state.worldId()) || !context.job().equals(id)
                || !context.origin().equals(job.origin()) || !context.attempt().equals(current.id())
                || context.generation() != job.generation() || !context.guard().equals(guard))
            return reject(Reason.STALE_OBSERVATION, work);
        Report report = observation.report();
        // A registered native source may account for known partial custody once
        // the original execution is stopped and cancellation forbids further work.
        // This path never returns an interrupted partial-custody Job to READY.
        boolean cancelledPartial = observation.kind() == StoppedKind.PARTIAL && report != null
                && report.terminal() != null && report.terminal().status() == ExecutionStatus.CANCELLED
                && report.effects() > 0 && (!report.receipts().isEmpty() || !report.resourceReceipts().isEmpty());
        boolean deliveredUnit=false;
        if(observation.kind()==StoppedKind.DELIVERED_UNIT)try {
            deliveredUnit=job.cancellationOutcome()==null && job.state()==State.INTERRUPTED
                    && LogAcquisition.is(current.bound().request().capability()) && job.attempts().size()==1
                    && ((IntValue)job.request().request().arguments().get("amount")).value()==2
                    && report.effects()==3 && report.receipts().isEmpty() && report.resourceReceipts().size()==3
                    && report.usage().getOrDefault(Budgets.Kind.ATTEMPTED_EFFECTS,0L)==3 && report.usage().getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L)==3
                    && report.resourceReceipts().stream().allMatch(r->r.quantity()==1)
                    && quantity(current,report.receipts(),report.resourceReceipts())==1;
        }catch(RuntimeException invalid){return reject(Reason.REQUEST_INVALID,work);}
        if (observation.kind() != StoppedKind.NO_EFFECT && observation.kind() != StoppedKind.EFFECT_COMPLETE
                && !cancelledPartial && !deliveredUnit)
            return reject(Reason.INTERRUPTED, work);
        if (!current.open() && current.effects() == report.effects() && current.usage().equals(report.usage())
                && current.receipts().equals(report.receipts()) && current.resourceReceipts().equals(report.resourceReceipts())
                && Objects.equals(current.terminal(), report.terminal())) return duplicate(job, work);
        if (cancelledPartial && job.state() != State.CANCELLING && job.cancellationOutcome() == null)
            return reject(Reason.INTERRUPTED, work);
        if(cancelledPartial && job.activity()!=null && job.cancellationOutcome()!=State.CANCELLED)
            return reject(Reason.INTERRUPTED,work);
        if (!job.guard().equals(guard) || !context.original().equals(current)
                || observation.kind() == StoppedKind.NO_EFFECT && (current.effects() != 0 || current.receiptCount() != 0))
            return reject(Reason.STALE_OBSERVATION, work);
        return observe(id, guard, report, caller, true, true, true, cancelledPartial);
    }
    /** Reopen the same assignment only from registered native evidence. No new attempt or allowance. */
    Change continueStopped(UUID id, Guard guard, StoppedEvidence evidence, long tick, TrustedContext caller) {
        thread(); var work = new Work();
        Job job = controlled(id, caller);
        if (job == null || !policy.controls(job.responsible(), job.origin())) return reject(Reason.AUTHORITY_DENIED, work);
        if (!ready()) return reject(unavailableReason(), work);
        if (recoveryAuthority == null || !recoveryAuthority.authentic(evidence)
                || evidence.observation().kind() != StoppedKind.CONTINUABLE || job.current() == null
                || !job.guard().equals(guard) || !evidence.context().equals(StoppedContext.of(job)))
            return reject(Reason.STALE_OBSERVATION, work);
        var attempt = job.current();
        var step = job.activity() == null ? null : job.activity().current();
        if (job.state() != State.INTERRUPTED || job.cancellationOutcome() != null || !attempt.open() || !attempt.uncertain()
                || step == null || !step.integrated() || step.assignmentExpiresTick() == null || !attempt.id().equals(step.attempt())
                || !attempt.worker().equals(job.responsible()) || attempt.executions().size() != 1
                || !attempt.executions().getFirst().runId().equals(attempt.id())
                || !attempt.executions().getFirst().artifact().equals(step.artifact())) return reject(Reason.INTERRUPTED, work);
        if (tick >= step.assignmentExpiresTick() || clock.millis() >= attempt.allowance().deadlineEpochMillis())
            return reject(Reason.BUDGET_EXHAUSTED, work);
        var report = evidence.observation().report();
        var prefix = report.resourceReceipts();
        if (attempt.effects() > report.effects() || attempt.receiptCount() > prefix.size()
                || report.effects() != ActivityRecipeEvidence.provedEffects(job,step,prefix)
                || !attempt.resourceReceipts().equals(prefix.subList(0, attempt.resourceReceipts().size()))
                || report.usage().getOrDefault(Budgets.Kind.COMMITTED_EFFECTS, 0L) != report.effects())
            return reject(Reason.STALE_OBSERVATION, work);
        return observe(id, guard, report, caller, true, true, true, false, true);
    }
    private Change observe(UUID id, Guard guard, Report report, TrustedContext caller,
                           boolean reconciliation, boolean certain) {
        return observe(id, guard, report, caller, reconciliation, certain, false);
    }
    private Change observe(UUID id, Guard guard, Report report, TrustedContext caller,
                           boolean reconciliation, boolean certain, boolean typedStopped) {
        return observe(id,guard,report,caller,reconciliation,certain,typedStopped,false);
    }
    private Change observe(UUID id, Guard guard, Report report, TrustedContext caller,
                           boolean reconciliation, boolean certain, boolean typedStopped,boolean cancelledPartial) {
        return observe(id, guard, report, caller, reconciliation, certain, typedStopped, cancelledPartial, false);
    }
    private Change observe(UUID id, Guard guard, Report report, TrustedContext caller,
                           boolean reconciliation, boolean certain, boolean typedStopped, boolean cancelledPartial,
                           boolean continuing) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if(job==null && history!=null && history.ready() && sameWorld(caller)) {
            Job archived=history.archived(id);
            if(archived!=null && policy.mayControl(caller,archived)) {
                Attempt attempt=archived.attempts().stream().filter(a->a.id().equals(report.attemptId())
                        && a.generation()==report.generation()).findFirst().orElse(null);
                return attempt!=null && archived.guard().equals(guard) && attempt.effects()==report.effects()
                        && attempt.usage().equals(report.usage()) && attempt.receipts().equals(report.receipts())
                        && attempt.resourceReceipts().equals(report.resourceReceipts()) && Objects.equals(attempt.terminal(),report.terminal())
                        ?duplicate(archived,work):reject(Reason.STALE_OBSERVATION,work);
            }
        }
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        if (!ready()) return reject(unavailableReason(), work);
        if(history!=null && history.archived(id)!=null) {
            Attempt attempt=job.attempts().stream().filter(a->a.id().equals(report.attemptId()) && a.generation()==report.generation()).findFirst().orElse(null);
            return attempt!=null && job.guard().equals(guard) && attempt.effects()==report.effects()
                    && attempt.usage().equals(report.usage()) && attempt.receipts().equals(report.receipts())
                    && attempt.resourceReceipts().equals(report.resourceReceipts()) && Objects.equals(attempt.terminal(),report.terminal())
                    ?duplicate(job,work):reject(Reason.STALE_OBSERVATION,work);
        }
        try {
            Attempt old = job.attempts().stream().filter(a -> a.id().equals(report.attemptId())
                    && a.generation() == report.generation()).findFirst().orElse(null);
            if (old == null) return reject(Reason.STALE_OBSERVATION, work);
            var integrated=job.activity()==null?null:job.activity().forAttempt(old.id());
            boolean journaled=integrated!=null && integrated.journaledProduction() || InstalledCraft.ID.equals(old.bound().request().capability());
            if(journaled && reconciliation && !typedStopped)return reject(Reason.STALE_OBSERVATION,work);
            if(integrated!=null && !integrated.exactChoice())integrated=null;
            boolean current = old.generation() == job.generation();
            if (reconciliation && (!current || job.state() != State.INTERRUPTED
                    && !(typedStopped && job.state() == State.CANCELLING) || !certain || !continuing && report.terminal() == null))
                return reject(Reason.STALE_OBSERVATION, work);
            Map<UUID, CropDelivery.CropReceipt> receipts = new LinkedHashMap<>();
            old.receipts().forEach(r -> receipts.put(r.receiptId(), r));
            for (var receipt : report.receipts()) {
                if(history!=null && history.receiptOwner(receipt.receiptId())!=null
                        && !history.receiptOwner(receipt.receiptId()).equals(id))return reject(Reason.REQUEST_INVALID,work);
                validateReceipt(old, receipt);
                var previous = receipts.putIfAbsent(receipt.receiptId(), receipt);
                if (previous != null && !previous.equals(receipt)) return reject(Reason.REQUEST_INVALID, work);
                for (Job other : state.jobs()) for (Attempt otherAttempt : other.attempts())
                    if (!otherAttempt.id().equals(old.id()) && otherAttempt.receipts().stream()
                            .anyMatch(r -> r.receiptId().equals(receipt.receiptId())))
                        return reject(Reason.REQUEST_INVALID, work);
            }
            Map<UUID, ResourceDelivery.Receipt> resources = new LinkedHashMap<>();
            old.resourceReceipts().forEach(r -> resources.put(r.receiptId(),r));
            for (var receipt : report.resourceReceipts()) {
                if(history!=null && history.receiptOwner(receipt.receiptId())!=null
                        && !history.receiptOwner(receipt.receiptId()).equals(id))return reject(Reason.REQUEST_INVALID,work);
                if(integrated==null)validateReceipt(old,receipt);
                else if(!ActivityRecipeEvidence.matches(job,old,integrated,receipt))
                    return reject(Reason.STALE_OBSERVATION,work);
                if(journaled && !resources.containsKey(receipt.receiptId()) && !activityAdapter.acknowledged(job,old,receipt))
                    return reject(Reason.STALE_OBSERVATION,work);
                var previous = resources.putIfAbsent(receipt.receiptId(),receipt);
                if (previous != null && !previous.equals(receipt) || receipts.containsKey(receipt.receiptId()))
                    return reject(Reason.REQUEST_INVALID,work);
                for (Job other : state.jobs()) for (Attempt a : other.attempts())
                    if (!a.id().equals(old.id()) && (a.resourceReceipts().stream().anyMatch(r -> r.receiptId().equals(receipt.receiptId()))
                            || a.receipts().stream().anyMatch(r -> r.receiptId().equals(receipt.receiptId()))))
                        return reject(Reason.REQUEST_INVALID,work);
            }
            if (receipts.size() + resources.size() + job.attempts().stream().filter(a -> !a.id().equals(old.id()))
                    .mapToInt(Attempt::receiptCount).sum() > settings.receipts())
                return reject(Reason.STORAGE_LIMIT_REACHED, work);
            var usage = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class); usage.putAll(old.usage());
            for (var entry : report.usage().entrySet()) {
                if (entry.getValue() > old.allowance().maximum(entry.getKey()))
                    return reject(Reason.BUDGET_EXHAUSTED, work);
                usage.merge(entry.getKey(), entry.getValue(), Math::max);
            }
            long effects = Math.max(old.effects(), report.effects());
            var delta = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class);
            for (var entry : usage.entrySet()) {
                long amount = entry.getValue() - old.usage().getOrDefault(entry.getKey(), 0L);
                if (amount != 0) delta.put(entry.getKey(), amount);
            }
            boolean obsolete = !current || old.terminal() != null && !reconciliation;
            List<CropDelivery.CropReceipt> merged = List.copyOf(receipts.values());
            List<ResourceDelivery.Receipt> mergedResources = List.copyOf(resources.values());
            long attributed=integrated==null?quantity(old,merged,mergedResources):
                    ActivityRecipeEvidence.quantity(job,old,integrated,mergedResources);
            long credit = obsolete ? old.credited() : Math.min(attributed,
                    ((IntValue)old.bound().request().arguments().get("amount")).value());
            Execution terminal = obsolete ? old.terminal() : report.terminal();
            if (!obsolete && terminal != null && terminal.status() == ExecutionStatus.SUCCEEDED
                    && !(LogisticsInvocation.registered(job.request().request().capability())
                        ? logisticsCompletion != null && logisticsCompletion.test(job, report) : completed(job,old,merged,mergedResources)))
                return reject(Reason.ACTION_FAILED, work);
            boolean uncertain = reconciliation ? false : old.uncertain()
                    || !obsolete && terminal != null && terminal.status() == ExecutionStatus.INTERRUPTED;
            if((job.activity()!=null || journaled) && terminal!=null && terminal.status()!=ExecutionStatus.SUCCEEDED && effects>0
                    && !completed(job,old,merged,mergedResources) && !cancelledPartial)uncertain=true;
            Attempt updated = attempt(old, old.executions(), usage, merged, effects, credit,
                    terminal, uncertain, old.cancellationDeliveries(), mergedResources);
            if (updated.equals(old)) return duplicate(job, work);
            if (current) {
                Change denied = guard(job, guard, work); if (denied != null) return denied;
            } // Historical owner evidence is fenced by the immutable attempt/generation, not current work.
            var rows = rows();
            for (Job ancestor : ancestors(id, rows))
                for (var entry : delta.entrySet())
                    if (Math.addExact(ancestor.usage().getOrDefault(entry.getKey(), 0L), entry.getValue())
                            > ancestor.allowance().maximum(entry.getKey()))
                        return reject(Reason.BUDGET_EXHAUSTED, work);
            var edit = new Edit(job);
            edit.attempts = job.attempts().stream().map(a -> a.id().equals(old.id()) ? updated : a).toList();
            if(cancelledPartial && job.activity()!=null)edit.activity=job.activity().cancelledCustody();
            if (continuing) {
                edit.activity = job.activity().continued(updated);
                edit.state = State.ACTIVE;
                edit.reason = null;
            } else if ((!obsolete && terminal != null && job.state() != State.INTERRUPTED) || reconciliation) {
                if (!reconciliation && terminal.status() == ExecutionStatus.INTERRUPTED) {
                    edit.state = State.INTERRUPTED; edit.reason = Reason.INTERRUPTED;
                } else if (job.cancellationOutcome() != null || job.state() == State.CANCELLING) {
                    edit.state = job.cancellationOutcome() == State.FAILED ? State.FAILED : State.CANCELLED;
                    edit.reason = edit.state == State.CANCELLED ? Reason.CANCELLED : Reason.ACTION_FAILED;
                } else switch (terminal.status()) {
                    case SUCCEEDED -> { edit.state = State.SUCCEEDED; edit.reason = null; }
                    case BLOCKED -> { edit.state = State.WAITING; edit.reason = terminal.reason(); }
                    case FAILED -> { edit.state = State.FAILED; edit.reason = terminal.reason(); }
                    case CANCELLED -> { edit.state = State.CANCELLED; edit.reason = Reason.CANCELLED; }
                    case INTERRUPTED -> {
                        edit.state = reconciliation ? State.READY : State.INTERRUPTED;
                        edit.reason = reconciliation ? null : Reason.INTERRUPTED;
                    }
                }
            }
            if(job.activity()!=null && !obsolete) {
                if(terminal!=null && terminal.status()==ExecutionStatus.SUCCEEDED && !updated.open()) {
                    edit.activity=job.activity().completed(updated);
                    if(!job.activity().current().integrated() || job.cancellationOutcome()==null && job.state()!=State.CANCELLING) {
                        long total=edit.attempts.stream().mapToLong(a->edit.activity.forAttempt(a.id()).creditedToGoal(a)).reduce(0,Math::addExact);
                        edit.state=total==((IntValue)job.request().request().arguments().get("amount")).value()?State.SUCCEEDED:State.WAITING;
                        edit.reason=null;
                    }
                } else if(updated.open() && terminal!=null) {
                    edit.state=State.INTERRUPTED;edit.reason=Reason.INTERRUPTED;
                }
            }
            Job changed = edit.finish(obsolete ? EventKind.LATE_EFFECTS
                    : reconciliation ? EventKind.RECONCILED : EventKind.OBSERVED, settings.events());
            rows.put(id, changed);
            // The assignment usage was updated once; ancestor aggregates include the same delta once.
            if (!delta.isEmpty()) for (Job ancestor : ancestors(id, rows)) {
                var charged = new Edit(rows.get(ancestor.id()));
                var amounts = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class);
                amounts.putAll(charged.usage);
                delta.forEach((k, v) -> amounts.merge(k, v, Math::addExact));
                charged.usage = amounts;
                Job value = charged.old.id().equals(id)
                        ? copyUsage(rows.get(id), amounts)
                        : charged.finish(EventKind.OBSERVED, settings.events());
                rows.put(value.id(), value);
            }
            if (!obsolete) propagate(rows, Set.of(id), work);
            return publish(rows, state.allocations(), rows.get(id), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NullPointerException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    public Change cancel(UUID id, Guard guard, TrustedContext caller) {
        thread(); var work = new Work(); Job job = controlled(id, caller);
        if(job==null && history!=null && history.ready() && sameWorld(caller)) {
            Job archived=history.archived(id);
            if(archived!=null && policy.mayControl(caller,archived))return duplicate(archived,work);
        }
        if (job == null) return reject(Reason.AUTHORITY_DENIED, work);
        if(job.state()==State.SUCCEEDED && BlueprintMaterials.valid(job.request().request())) {
            Change denied=guard(job,guard,work);if(denied!=null)return denied;
            var edit=new Edit(job);edit.state=State.CANCELLED;edit.reason=Reason.CANCELLED;
            var rows=rows();rows.put(id,edit.finish(EventKind.CANCEL_REQUESTED,settings.events()));
            return publish(rows,state.allocations(),rows.get(id),null,0);
        }
        if (job.state().terminal() || job.state() == State.CANCELLING) return duplicate(job, work);
        Change denied = guard(job, guard, work); if (denied != null) return denied;
        try {
            var rows = rows(); cascade(rows, id, State.CANCELLED, work, new HashSet<>());
            propagate(rows, Set.of(id), work);
            return publish(rows, state.allocations(), rows.get(id), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (ArithmeticException overflow) { return reject(Reason.BUDGET_EXHAUSTED, work); }
    }
    /** Fail-closed preparation invalidation uses the same child cancellation fences as ordinary Jobs. */
    public Change failBlueprint(UUID id,Guard guard,Reason reason,TrustedContext caller) {
        thread();var work=new Work();var root=controlled(id,caller);
        if(root==null)return reject(Reason.AUTHORITY_DENIED,work);
        Change denied=guard(root,guard,work);if(denied!=null)return denied;
        if(!BlueprintMaterials.valid(root.request().request()) || root.state().terminal())return reject(Reason.REQUEST_INVALID,work);
        var rows=rows();cascade(rows,id,State.FAILED,work,new HashSet<>());var edit=new Edit(rows.get(id));edit.reason=reason;
        rows.put(id,edit.finish(EventKind.TRANSITIONED,settings.events()));return publish(rows,state.allocations(),rows.get(id),null,work.edges);
    }
    /** Allocate real deposited output; neither physical stock nor a resource lease is created. */
    public Change allocate(Allocation allocation, Guard demandGuard, TrustedContext caller) {
        return allocate(allocation, demandGuard, Long.MAX_VALUE, caller);
    }
    /** IMP-018 bounds partial native deposit receipts by the proposed producer/demand unit total. */
    public Change allocate(Allocation allocation, Guard demandGuard, long pairMaximum, TrustedContext caller) {
        thread(); var work = new Work();
        if(allocation.material())return reject(Reason.REQUEST_INVALID,work);
        Change replay=allocationReplay(allocation,caller,work);if(replay!=null)return replay;
        Job demand = controlled(allocation.demand(), caller);
        Job producer = controlled(allocation.producer(), caller);
        if(producer==null && history!=null && history.ready() && sameWorld(caller)) {
            var archived=history.archived(allocation.producer());
            if(archived!=null && policy.mayControl(caller,archived))producer=archived;
        }
        if (demand == null || producer == null || !producer.origin().equals(demand.origin()))
            return reject(Reason.AUTHORITY_DENIED, work);
        // A direct oak request promises newly acquired output from this invocation.
        // Historical production evidence is not a downstream material-demand contract.
        if (ResourceDelivery.resource(demand.request().request().capability()))
            return reject(Reason.REQUEST_INVALID, work);
        Change denied = guard(demand, demandGuard, work); if (denied != null) return denied;
        try {
            Snapshot base=withHistorical(List.of(producer.id()));
            var rows=new LinkedHashMap<UUID,Job>();base.jobs().forEach(j->rows.put(j.id(),j));
            if (base.allocations().size() == settings.allocations()) return reject(Reason.STORAGE_LIMIT_REACHED, work);
            if (demand.state() != State.READY || !dependenciesSucceeded(demand, rows, work)
                    || !sameBindings(producer.request(), demand.request()))
                return reject(Reason.REQUEST_INVALID, work);
            Attempt attempt = producer.attempts().stream().filter(a -> a.id().equals(allocation.attempt())).findFirst().orElseThrow();
            if (attempt.terminal() == null || attempt.uncertain()) return reject(Reason.STALE_OBSERVATION, work);
            var receipt = credit(attempt,allocation.receipt()).filter(Credit::deposit).orElseThrow();
            if (pairMaximum < 1) return reject(Reason.REQUEST_INVALID, work);
            long receiptUse = 0, batchUse = 0, demandUse = 0, pairUse = 0;
            for (Allocation used : base.allocations()) {
                if(used.material())continue;
                if (used.demand().equals(demand.id())) demandUse = Math.addExact(demandUse, used.quantity());
                if (used.demand().equals(demand.id()) && used.producer().equals(producer.id()))
                    pairUse = Math.addExact(pairUse, used.quantity());
                if (used.producer().equals(producer.id()) && used.attempt().equals(attempt.id())) {
                    if (used.receipt().equals(receipt.receiptId())) receiptUse = Math.addExact(receiptUse, used.quantity());
                    var other = credit(attempt,used.receipt()).orElseThrow();
                    if (other.batchId().equals(receipt.batchId()) && other.runId().equals(receipt.runId()))
                        batchUse = Math.addExact(batchUse, used.quantity());
                }
            }
            long needed = ((IntValue)demand.request().request().arguments().get("amount")).value();
            long batch = batchQuantity(attempt, receipt.runId(), receipt.batchId());
            if (Math.addExact(pairUse, allocation.quantity()) > pairMaximum
                    || Math.addExact(receiptUse, allocation.quantity()) > receipt.quantity()
                    || Math.addExact(batchUse, allocation.quantity()) > batch
                    || Math.addExact(demandUse, allocation.quantity()) > needed - demand.fulfilled())
                return reject(Reason.RESOURCE_MISSING, work);
            var allocations = new ArrayList<>(base.allocations()); allocations.add(allocation);
            var edit = new Edit(demand);
            if (demandUse + allocation.quantity() + demand.fulfilled() == needed) {
                edit.state = State.SUCCEEDED; edit.reason = null;
            }
            Job changed = edit.finish(EventKind.ALLOCATED, settings.events()); rows.put(demand.id(), changed);
            propagate(rows, Set.of(demand.id()), work);
            return publish(rows, allocations, rows.get(demand.id()), null, work.edges);
        } catch (Limited limited) { return reject(limited.reason, work); }
        catch (IllegalArgumentException | NoSuchElementException | ArithmeticException invalid) {
            return reject(Reason.REQUEST_INVALID, work);
        }
    }
    public boolean rootsComplete() {
        thread();return !readOnly && !fenced && (history==null || history.ready());
    }
    public Roots protectedRoots() {
        thread(); var artifacts = new HashSet<ArtifactRef>(); var runs = new HashSet<UUID>(); var jobs = new HashSet<UUID>();
        for (Snapshot snapshot : pending == null ? List.of(state) : List.of(state, pending))
            for (Job job : snapshot.jobs()) {
                jobs.add(job.id()); jobs.addAll(job.dependencies()); jobs.addAll(job.children());
                if(job.activity()!=null) {
                    job.activity().steps().forEach(s->artifacts.add(s.artifact()));
                    var control=job.activity().production();
                    if(control!=null && control.plan()!=null && !job.state().terminal())
                        control.plan().methods().values().forEach(p->artifacts.add(
                                new ArtifactRef(new CapabilityId(p.capability().name(),1),p.artifactHash())));
                }
                if(job.preparation()!=null && job.preparation().method()!=null)artifacts.add(job.preparation().method());
                for (Attempt a : job.attempts()) {
                    runs.add(a.id());
                    for (var ref : a.executions()) { runs.add(ref.runId()); artifacts.addAll(ref.pinned()); }
                }
            }
        if(history!=null && history.ready()) {
            Roots archived=history.roots();artifacts.addAll(archived.artifacts());runs.addAll(archived.runs());jobs.addAll(archived.jobs());
        }
        return new Roots(artifacts, runs, jobs, rootsComplete());
    }
    /** One ack, or one durable notification preparation, per tick. */
    public void tick() {
        thread();
        if (fenced || readOnly) { writes.clear(); return; }
        Written written = writes.poll();
        if (written != null) {
            if (pending == null || written.error() != null || !pending.equals(written.snapshot())
                    || written.completedAt() > deadline) {
                fenced = true; failure = Reason.STORAGE_UNAVAILABLE; afterWrite = null; return;
            }
            if(publicationTimings.size()==64)publicationTimings.removeFirst();
            publicationTimings.addLast(new PublicationTiming(pending.revision(),Math.max(0,written.completedNanos()-publicationStartedNanos)));
            state = pending; pending = null;
            Runnable after = afterWrite; afterWrite = null;
            if (after != null) try { after.run(); }
            catch (RuntimeException notificationFailure) { failure = Reason.ACTION_FAILED; }
            return;
        }
        if (pending != null) {
            if (clock.millis() >= deadline) { fenced = true; afterWrite = null; failure = Reason.STORAGE_UNAVAILABLE; }
            return;
        }
        for (Job job : state.jobs()) if (job.state() == State.CANCELLING && job.current() != null
                && job.current().open() && job.current().cancellationDeliveries() < settings.cancellationDeliveries()) {
            Attempt a = job.current();
            Attempt next = attempt(a, a.executions(), a.usage(), a.receipts(), a.effects(), a.credited(),
                    a.terminal(), a.uncertain(), a.cancellationDeliveries() + 1);
            var cancellation = new Cancellation(job.id(), a.id(), a.generation(), job.origin());
            replaceAttempt(job, next, EventKind.CANCEL_DELIVERY, state.allocations(), new Work(),
                    () -> cancellations.request(cancellation));
            return;
        }
    }
    private Change replaceAttempt(Job job, Attempt next, EventKind kind, List<Allocation> allocations,
                                  Work work, Runnable after) {
        try {
            var edit = new Edit(job);
            edit.attempts = job.attempts().stream().map(a -> a.id().equals(next.id()) ? next : a).toList();
            Job changed = edit.finish(kind, settings.events()); var rows = rows(); rows.put(job.id(), changed);
            return publish(rows, allocations, changed, after, work.edges);
        } catch (ArithmeticException overflow) { return reject(Reason.BUDGET_EXHAUSTED, work); }
    }
    private Change publish(Map<UUID, Job> rows, List<Allocation> allocations, Job changed,
                           Runnable after, int inspectedEdges) {
        return publish(rows,allocations,changed,after,inspectedEdges,false);
    }
    private Change publish(Map<UUID, Job> rows, List<Allocation> allocations, Job changed,
                           Runnable after, int inspectedEdges,boolean archival) {
        try {
            if (!storageReady() || archiving!=null && !archival)
                return new Change(Code.REJECTED, null, unavailableReason(), inspectedEdges);
            // Propagation can update accounting and state in the same transaction.
            // Publish one revision per changed job, including its bounded event summaries.
            for (Job prior : state.jobs()) {
                Job updated = rows.get(prior.id());
                if (updated != null && updated.revision() > Math.addExact(prior.revision(),1)) {
                    long revision = Math.addExact(prior.revision(),1);
                    var events = updated.events().stream().map(event -> event.revision() > prior.revision()
                            ? new Event(revision,event.kind(),event.attempt(),event.generation()) : event).toList();
                    rows.put(updated.id(),new Job(updated.id(),updated.submissionId(),revision,updated.request(),updated.parent(),
                            updated.dependencies(),updated.children(),updated.state(),updated.reason(),updated.cancellationOutcome(),
                            updated.allowance(),updated.usage(),updated.generation(),updated.attempts(),events,updated.preparation(),updated.activity(),updated.assistance()));
                }
            }
            Snapshot next = new Snapshot(state.worldId(), Math.addExact(state.revision(), 1),
                    List.copyOf(rows.values()), allocations);
            if(next.jobs().stream().anyMatch(j->j.activity()!=null)) {
                validateSnapshot(next,settings,validatedJobs::contains);
                validatedJobs=identitySet(next.jobs());
            }
            if(history!=null)try{history.validateHot(next);}
            catch(IllegalArgumentException replay){return new Change(Code.REJECTED,null,Reason.REQUEST_INVALID,inspectedEdges);}
            if (!retentionGuard.test(next)) return new Change(Code.REJECTED, null, Reason.STORAGE_UNAVAILABLE, inspectedEdges);
            deadline = Math.addExact(clock.millis(), settings.publicationMillis());
            pending = next; afterWrite = after;publicationStartedNanos=System.nanoTime();
            if(publicationObserver!=null)publicationObserver.accept(new PublicationObservation(state,next));
            storage.replace(state, next).whenComplete((value, error) ->
                    writes.add(new Written(value, error, clock.millis(),System.nanoTime())));
            return new Change(Code.PENDING, changed == null ? null : rows.get(changed.id()), null, inspectedEdges);
        } catch (RuntimeException error) {
            fenced = true; afterWrite = null; failure = Reason.STORAGE_UNAVAILABLE;
            return new Change(Code.REJECTED, null, failure, inspectedEdges);
        }
    }
    private Job fresh(UUID id, UUID submission, ValidatedRequest bound, UUID parent,
                      Budgets.Limits allowance, List<UUID> dependencies) {
        return new Job(id, submission, 1, bound, parent, dependencies, List.of(),
                dependencies.isEmpty() ? State.READY : State.WAITING, null, null, allowance,
                Map.of(), 0, List.of(), List.of(new Event(1, EventKind.CREATED, null, 0)));
    }
    private Change guard(Job job, Guard guard, Work work) {
        if (!ready()) return reject(unavailableReason(), work);
        if(history!=null && history.archived(job.id())!=null)return reject(Reason.STALE_OBSERVATION,work);
        if (guard == null || !job.guard().equals(guard))
            return new Change(Code.CONFLICT, null, Reason.STALE_OBSERVATION, work.edges);
        return null;
    }
    private Job controlled(UUID id, TrustedContext caller) {
        Job job = find(id);
        return job != null && sameWorld(caller) && policy.mayControl(caller, job) ? job : null;
    }
    private boolean sameWorld(TrustedContext caller) {
        return caller != null && caller.scope().worldId().equals(state.worldId());
    }
    private Job find(UUID id) { return state.jobs().stream().filter(j -> j.id().equals(id)).findFirst().orElse(null); }
    private Job historicalFind(UUID id) {
        Job job=find(id);return job!=null || history==null?job:history.archived(id);
    }
    private Snapshot withHistorical(Collection<UUID> references) {
        if(history==null)return state;
        var jobs=rows();var allocations=new LinkedHashMap<UUID,Allocation>();state.allocations().forEach(a->allocations.put(a.id(),a));
        for(UUID id:references)if(!jobs.containsKey(id)) {
            Snapshot component=history.component(id);if(component==null)continue;
            for(Job job:component.jobs())jobs.putIfAbsent(job.id(),job);
            for(Allocation allocation:component.allocations())allocations.putIfAbsent(allocation.id(),allocation);
        }
        checkCapacity(jobs);
        if(allocations.size()>settings.allocations())throw new Limited(Reason.STORAGE_LIMIT_REACHED);
        return new Snapshot(state.worldId(),state.revision(),List.copyOf(jobs.values()),List.copyOf(allocations.values()));
    }
    private LinkedHashMap<UUID, Job> rows() {
        var rows = new LinkedHashMap<UUID, Job>(); state.jobs().forEach(j -> rows.put(j.id(), j)); return rows;
    }
    private Change reject(Reason reason, Work work) {
        return new Change(Code.REJECTED, null, Objects.requireNonNull(reason), Math.min(work.edges, settings.edges()));
    }
    private Change duplicate(Job job, Work work) { return new Change(Code.DUPLICATE, job, null, work.edges); }
    private Change allocationReplay(Allocation allocation,TrustedContext caller,Work work) {
        Allocation existing=state.allocations().stream().filter(a->a.id().equals(allocation.id())).findFirst().orElse(null);
        if(existing==null && history!=null && history.ready())existing=history.allocation(allocation.id());
        if(existing==null)return null;
        if(!sameWorld(caller))return reject(Reason.AUTHORITY_DENIED,work);
        Job demand=historicalFind(existing.demand());
        if(demand==null || !policy.mayControl(caller,demand))return reject(Reason.AUTHORITY_DENIED,work);
        return existing.equals(allocation)?duplicate(demand,work):reject(Reason.REQUEST_INVALID,work);
    }
    private void checkCapacity(Map<UUID, Job> rows) {
        if (rows.size() > settings.total() || rows.values().stream().filter(j -> !j.state().terminal()).count() > settings.active())
            throw new Limited(Reason.STORAGE_LIMIT_REACHED);
    }
    private void checkGraph(UUID id, Map<UUID, Job> rows, Work work) {
        graph(id, rows, work, new HashSet<>(), 0);
    }
    private void graph(UUID id, Map<UUID, Job> rows, Work work, Set<UUID> path, int depth) {
        if (depth > settings.depth()) throw new Limited(Reason.BUDGET_EXHAUSTED);
        if (!path.add(id)) throw new Limited(Reason.REQUEST_INVALID);
        Job job = rows.get(id); if (job == null) throw new Limited(Reason.REQUEST_INVALID);
        for (UUID dependency : job.dependencies()) {
            work.edge(); Job needed = rows.get(dependency);
            if (needed == null || !needed.origin().equals(job.origin())) throw new Limited(Reason.AUTHORITY_DENIED);
            graph(dependency, rows, work, path, depth + 1);
        }
        path.remove(id);
    }
    private boolean dependenciesSucceeded(Job job, Map<UUID, Job> rows, Work work) {
        for (UUID id : job.dependencies()) { work.edge(); if (rows.get(id).state() != State.SUCCEEDED) return false; }
        return true;
    }
    private Job dependencyState(Job job, Map<UUID, Job> rows, boolean increment) {
        if(job.activity()!=null)return job;
        boolean ready = job.dependencies().stream().allMatch(id -> rows.get(id).state() == State.SUCCEEDED);
        if (job.state() == State.READY && !ready || job.state() == State.WAITING && ready && job.reason() == null) {
            var edit = new Edit(job); edit.state = ready ? State.READY : State.WAITING;
            return increment ? edit.finish(EventKind.TRANSITIONED, settings.events())
                    : new Job(job.id(), job.submissionId(), job.revision(), job.request(), job.parent(), job.dependencies(),
                    job.children(), edit.state, job.reason(), job.cancellationOutcome(), job.allowance(),
                    job.usage(), job.generation(), job.attempts(), job.events(),job.preparation(),job.activity(),job.assistance());
        }
        return job;
    }
    private void propagate(Map<UUID, Job> rows, Set<UUID> changed, Work work) {
        Map<UUID, List<UUID>> reverse = new HashMap<>();
        for (Job job : rows.values()) for (UUID dep : job.dependencies())
            reverse.computeIfAbsent(dep, ignored -> new ArrayList<>()).add(job.id());
        var queue = new ArrayDeque<>(changed); var visited = new HashSet<UUID>();
        while (!queue.isEmpty()) {
            UUID id = queue.removeFirst(); if (!visited.add(id)) continue;
            for (UUID dependent : reverse.getOrDefault(id, List.of())) {
                work.edge(); Job job = rows.get(dependent);
                if (job.state().terminal()) continue;
                Job child = rows.get(id);
                if (child.state() == State.CANCELLED || child.state() == State.FAILED)
                    cascade(rows, dependent, child.state() == State.CANCELLED ? State.CANCELLED : State.FAILED,
                            work, new HashSet<>());
                else if (job.state() == State.WAITING && (job.reason() == null || job.reason() == Reason.INTERRUPTED)
                        && (job.current() == null || !job.current().open())
                        && dependenciesSucceeded(job, rows, work)) {
                    var edit = new Edit(job); edit.state = job.request().request().capability().equals(PlanningGoals.ID)
                            && PlanningGoals.covers(job.request().request(),job.children().stream().map(childId->rows.get(childId).request().request()).toList())
                            ? State.SUCCEEDED : State.READY; edit.reason = null;
                    rows.put(dependent, edit.finish(EventKind.TRANSITIONED, settings.events()));
                }
                if (rows.get(dependent).state().terminal()) queue.addLast(dependent);
            }
        }
        for (Job job : List.copyOf(rows.values())) if (job.state() == State.CANCELLING
                && (job.current() == null || !job.current().open())
                && job.children().stream().allMatch(id -> rows.get(id).state().terminal())) {
            var edit = new Edit(job);
            edit.state = job.cancellationOutcome() == State.FAILED ? State.FAILED : State.CANCELLED;
            edit.reason = edit.state == State.CANCELLED ? Reason.CANCELLED : Reason.ACTION_FAILED;
            rows.put(job.id(), edit.finish(EventKind.TRANSITIONED, settings.events()));
        }
    }
    private void cascade(Map<UUID, Job> rows, UUID id, State terminal, Work work, Set<UUID> visited) {
        if (!visited.add(id)) return;
        Job job = rows.get(id); if (job.state().terminal()) return;
        if (job.cancellationOutcome() == State.FAILED) terminal = State.FAILED;
        if (job.state() == State.CANCELLING && job.cancellationOutcome() == terminal) return;
        for (UUID child : job.children()) { work.edge(); cascade(rows, child, terminal, work, visited); }
        boolean open = job.current() != null && job.current().open()
                || job.children().stream().anyMatch(child -> !rows.get(child).state().terminal());
        var edit = new Edit(job); edit.cancellationOutcome = terminal;
        edit.state = open ? State.CANCELLING : terminal;
        edit.reason = terminal == State.CANCELLED ? Reason.CANCELLED : Reason.ACTION_FAILED;
        rows.put(id, edit.finish(EventKind.CANCEL_REQUESTED, settings.events()));
    }
    private List<Job> ancestors(UUID id, Map<UUID, Job> rows) {
        var result = new ArrayList<Job>(); var seen = new HashSet<UUID>();
        while (id != null) {
            if (result.size() > settings.depth() || !seen.add(id)) throw new Limited(Reason.BUDGET_EXHAUSTED);
            Job job = rows.get(id); if (job == null) throw new Limited(Reason.REQUEST_INVALID);
            result.add(job); id = job.parent();
        }
        return result;
    }
    private long available(UUID id, Budgets.Kind kind, Map<UUID, Job> rows) {
        Job job = rows.get(id); long reserved = 0;
        for (Job child : rows.values()) if (ancestors(child.id(), rows).stream().anyMatch(a -> a.id().equals(id)))
            for (Attempt a : child.attempts()) if (a.open())
                reserved = Math.addExact(reserved, a.allowance().maximum(kind) - a.usage().getOrDefault(kind, 0L));
        return Math.subtractExact(Math.subtractExact(job.allowance().maximum(kind),
                job.usage().getOrDefault(kind, 0L)), reserved);
    }
    private void debit(Map<UUID, Job> rows, UUID id, Map<Budgets.Kind, Long> delta, EventKind event) {
        for (Job ancestor : ancestors(id, rows)) {
            var edit = new Edit(rows.get(ancestor.id()));
            var values = new EnumMap<Budgets.Kind, Long>(Budgets.Kind.class); values.putAll(edit.usage);
            delta.forEach((kind, amount) -> values.merge(kind, amount, Math::addExact)); edit.usage = values;
            rows.put(ancestor.id(), edit.finish(event, settings.events()));
        }
    }
    private static void envelope(Budgets.Limits child, Budgets.Limits parent) {
        if (child == null || child.deadlineEpochMillis() > parent.deadlineEpochMillis())
            throw new Limited(Reason.BUDGET_EXHAUSTED);
        for (Budgets.Kind kind : Budgets.Kind.values())
            if (child.maximum(kind) > parent.maximum(kind)) throw new Limited(Reason.BUDGET_EXHAUSTED);
    }
    private ValidatedRequest remainingRequest(Job job, ActorRef worker) {
        var original=job.request().request();
        var args = new HashMap<>(original.arguments()); args.put("actor", new ActorValue(worker));
        long allocated = state.allocations().stream().filter(a -> a.demand().equals(job.id()) && !a.material())
                .mapToLong(Allocation::quantity).reduce(0, Math::addExact);
        long remaining = ((IntValue)args.get("amount")).value() - job.fulfilled() - allocated;
        if (remaining <= 0) throw new Limited(Reason.REQUEST_INVALID);
        if(job.activity()!=null) {
            var step=job.activity().current();if(step==null || step.goalCredit()>remaining)throw new Limited(Reason.REQUEST_INVALID);
            if(step.integrated())return new ValidatedRequest(step.invocation(),job.origin(),job.request().observation());
            remaining=step.quantity();
        }
        args.put("amount", new IntValue(remaining));
        return new ValidatedRequest(new CapabilityRequest(original.capability(),args,original.heldTable()),
                job.origin(), job.request().observation());
    }
    private static Attempt attempt(Attempt old, List<ExecutionReference> refs, Map<Budgets.Kind, Long> usage,
                                   List<CropDelivery.CropReceipt> receipts, long effects, long credited,
                                   Execution terminal, boolean uncertain, int deliveries) {
        return attempt(old,refs,usage,receipts,effects,credited,terminal,uncertain,deliveries,old.resourceReceipts());
    }
    private static Attempt attempt(Attempt old,List<ExecutionReference> refs,Map<Budgets.Kind,Long> usage,
                                   List<CropDelivery.CropReceipt> receipts,long effects,long credited,
                                   Execution terminal,boolean uncertain,int deliveries,List<ResourceDelivery.Receipt> resources) {
        return new Attempt(old.id(), old.generation(), old.worker(), old.bound(), old.allowance(),
                refs, usage, receipts, effects, credited, terminal, uncertain, deliveries,resources);
    }
    private static Job copyUsage(Job job, Map<Budgets.Kind, Long> usage) {
        return new Job(job.id(), job.submissionId(), job.revision(), job.request(), job.parent(),
                job.dependencies(), job.children(), job.state(), job.reason(), job.cancellationOutcome(),
                job.allowance(), usage, job.generation(), job.attempts(), job.events(),job.preparation(),job.activity(),job.assistance());
    }
    private static void validateReceipt(Attempt attempt, CropDelivery.CropReceipt receipt) {
        if (!attempt.bound().request().capability().equals(CropDelivery.ID)
                || attempt.executions().stream().noneMatch(r -> r.runId().equals(receipt.runId()))
                || !receipt.actor().equals(attempt.worker())
                || !receipt.source().equals(((AreaValue)attempt.bound().request().arguments().get("source")).value())
                || !receipt.destination().equals(((ContainerValue)attempt.bound().request().arguments().get("destination")).value()))
            throw new Limited(Reason.AUTHORITY_DENIED);
    }
    private static void validateReceipt(Attempt attempt,ResourceDelivery.Receipt receipt) {
        if (!ResourceDelivery.resource(attempt.bound().request().capability())
                || attempt.executions().stream().noneMatch(r -> r.runId().equals(receipt.runId()))
                || InstalledCraft.ID.equals(attempt.bound().request().capability()) && (receipt.choice()==null
                    || !receipt.choice().attempt().equals(attempt.id()) || receipt.choice().generation()!=attempt.generation())
                || !ResourceDelivery.matches(attempt.bound(),receipt.runId(),receipt))
            throw new Limited(Reason.AUTHORITY_DENIED);
    }
    private static boolean completed(Job job,Attempt attempt,List<CropDelivery.CropReceipt> crops,List<ResourceDelivery.Receipt> resources) {
        var step=job.activity()==null?null:job.activity().forAttempt(attempt.id());
        return step==null?attempt.executions().stream().anyMatch(r->ResourceDelivery.completed(attempt.bound(),r.runId(),crops,resources)):
                ActivityRecipeEvidence.completed(job,attempt,step,crops,resources);
    }
    private static long quantity(Attempt attempt, List<CropDelivery.CropReceipt> receipts) {
        return quantity(attempt,receipts,attempt.resourceReceipts());
    }
    private static long quantity(Attempt attempt,List<CropDelivery.CropReceipt> receipts,List<ResourceDelivery.Receipt> resources) {
        if (ResourceDelivery.resource(attempt.bound().request().capability())) {
            if (!receipts.isEmpty()) throw new IllegalArgumentException("Crop evidence for oak");
            long total=0;
            for (var run : attempt.executions()) total=Math.addExact(total,ResourceDelivery.quantity(attempt.bound(),
                    run.runId(),resources.stream().filter(r -> r.runId().equals(run.runId())).toList()));
            return total;
        }
        if (!resources.isEmpty()) throw new IllegalArgumentException("Resource evidence for wheat");
        var batches = new HashSet<List<UUID>>(); long result = 0;
        for (var receipt : receipts) batches.add(List.of(receipt.runId(), receipt.batchId()));
        for (var batch : batches) result = Math.addExact(result, batchQuantity(receipts, batch.getFirst(), batch.getLast()));
        return result;
    }
    private static long batchQuantity(List<CropDelivery.CropReceipt> receipts, UUID run, UUID batch) {
        long[] stages = new long[3];
        for (var receipt : receipts) if (receipt.runId().equals(run) && receipt.batchId().equals(batch))
            stages[receipt.stage().ordinal()] = Math.addExact(stages[receipt.stage().ordinal()], receipt.wheat());
        return Math.min(stages[0], Math.min(stages[1], stages[2]));
    }
    private record Credit(UUID receiptId,UUID runId,UUID batchId,long quantity,boolean deposit) { }
    private static Optional<Credit> credit(Attempt a,UUID id) {
        if (ResourceDelivery.resource(a.bound().request().capability()))
            return a.resourceReceipts().stream().filter(r -> r.receiptId().equals(id)).findFirst()
                    .map(r -> new Credit(r.receiptId(),r.runId(),r.batchId(),r.quantity(),r.stage()==ResourceDelivery.Stage.DEPOSIT));
        return a.receipts().stream().filter(r -> r.receiptId().equals(id)).findFirst()
                .map(r -> new Credit(r.receiptId(),r.runId(),r.batchId(),r.wheat(),r.stage()==CropDelivery.Stage.DEPOSIT));
    }
    private static long batchQuantity(Attempt a,UUID run,UUID batch) {
        return ResourceDelivery.resource(a.bound().request().capability())
                ? ResourceDelivery.quantity(a.bound(),run,a.resourceReceipts().stream()
                        .filter(r -> r.runId().equals(run) && r.batchId().equals(batch)).toList())
                : batchQuantity(a.receipts(),run,batch);
    }
    private static Map<String,Value> withWorker(Map<String,Value> original, ActorRef worker) {
        var values = new HashMap<>(original); values.put("actor",new ActorValue(worker)); return values;
    }
    private static boolean sameBindings(ValidatedRequest a, ValidatedRequest b) {
        var left = new HashMap<>(a.request().arguments()); var right = new HashMap<>(b.request().arguments());
        left.remove("amount"); right.remove("amount");
        return a.context().equals(b.context()) && a.request().capability().equals(b.request().capability())
                && a.request().heldTable()==b.request().heldTable() && left.equals(right);
    }
    /** Bounded load/import verification. No unknown field or graph becomes active by parsing alone. */
    public static void validateSnapshot(Snapshot snapshot, Settings settings) {
        validateSnapshot(snapshot, settings, job -> false);
    }
    /** Jobs are immutable: an instance that already passed skips its job-local checks; cross-job invariants always run. */
    static void validateSnapshot(Snapshot snapshot, Settings settings, java.util.function.Predicate<Job> alreadyValidated) {
        if (snapshot.jobs().size() > settings.total()
                || snapshot.jobs().stream().filter(j -> !j.state().terminal()).count() > settings.active()
                || snapshot.allocations().size() > settings.allocations()) throw new IllegalArgumentException("Job quota");
        Map<UUID, Job> rows = new HashMap<>(); snapshot.jobs().forEach(j -> rows.put(j.id(), j));
        for (Allocation allocation : snapshot.allocations()) {
            if(allocation.material()){validateMaterialAllocation(allocation,snapshot);continue;}
            Job producer = rows.get(allocation.producer()), demand = rows.get(allocation.demand());
            if (producer == null || demand == null || producer.id().equals(demand.id())
                    || ResourceDelivery.resource(demand.request().request().capability())
                    || !sameBindings(producer.request(), demand.request()))
                throw new IllegalArgumentException("Allocation scope/bindings");
            Attempt attempt = producer.attempts().stream().filter(a -> a.id().equals(allocation.attempt()))
                    .findFirst().orElseThrow(() -> new IllegalArgumentException("Allocation attempt"));
            var receipt = credit(attempt,allocation.receipt()).orElseThrow(() -> new IllegalArgumentException("Allocation receipt"));
            if (attempt.open() || !receipt.deposit())
                throw new IllegalArgumentException("Unobserved allocation");
            long receiptSpent = 0, batchSpent = 0, demandSpent = 0;
            for (Allocation other : snapshot.allocations()) {
                if(other.material())continue;
                if (other.receipt().equals(receipt.receiptId())) receiptSpent = Math.addExact(receiptSpent, other.quantity());
                if (other.producer().equals(producer.id()) && other.attempt().equals(attempt.id())) {
                    var source = credit(attempt,other.receipt());
                    if (source.isPresent() && source.get().batchId().equals(receipt.batchId())
                            && source.get().runId().equals(receipt.runId())) batchSpent = Math.addExact(batchSpent, other.quantity());
                }
                if (other.demand().equals(demand.id())) demandSpent = Math.addExact(demandSpent, other.quantity());
            }
            if (receiptSpent > receipt.quantity() || batchSpent > batchQuantity(attempt, receipt.runId(), receipt.batchId())
                    || Math.addExact(demandSpent, demand.fulfilled()) > ((IntValue)demand.request().request().arguments().get("amount")).value())
                throw new IllegalArgumentException("Allocation overspent");
        }
        Set<UUID> attempts = new HashSet<>(), receipts = new HashSet<>(), openWorkers = new HashSet<>();
        for (Job job : snapshot.jobs()) {
            if (job.children().size() > settings.children() || job.dependencies().size() > settings.children()
                    || job.attempts().size() > settings.attempts() || job.events().size() > settings.events()
                    || job.attempts().stream().mapToInt(Attempt::receiptCount).sum() > settings.receipts()
                    || job.attempts().stream().anyMatch(a -> a.cancellationDeliveries() > settings.cancellationDeliveries()))
                throw new IllegalArgumentException("Configured job bounds");
            boolean fresh=!alreadyValidated.test(job);
            if(fresh && job.activity()!=null)job.activity().validate(job);
            if(job.assistance()!=null && (job.activity()==null || job.activity().production()==null || job.parent()!=null
                    || !AssistanceRuntimeAdapter.current(job,job.assistance())
                    || job.assistance().waiting() && !job.state().terminal()
                        && (!job.waitingForAssistance() || job.activity().current()!=null
                            || job.current()!=null && job.current().open())))
                throw new IllegalArgumentException("Assistance must belong to the original waiting root");
            boolean goal=job.request().request().capability().equals(PlanningGoals.ID);
            boolean staging=job.request().request().capability().equals(BlueprintMaterials.ID);
            boolean logistics = LogisticsInvocation.registered(job.request().request().capability());
            if ((!ResourceDelivery.isDelivery(job.request().request().capability()) && !goal && !staging && !logistics)
                    || logistics && (!LogisticsInvocation.valid(job.request().request()) || job.parent()!=null
                        || job.activity()!=null || job.preparation()!=null || !job.dependencies().isEmpty()
                        || !job.children().isEmpty() || job.attempts().size()>1)
                    || InstalledCraft.ID.equals(job.request().request().capability()) && !InstalledCraft.valid(job.request().request())
                    || goal && (!PlanningGoals.valid(job.request().request()) || !job.attempts().isEmpty())
                    || staging && (!BlueprintMaterials.valid(job.request().request()) || !job.attempts().isEmpty()
                            || job.preparation()==null || job.preparation().method()!=null)
                    || !(job.request().request().arguments().get("amount") instanceof IntValue quantity)
                    || quantity.value() < (staging?0:1) || quantity.value() > 64
                    || !(job.request().request().arguments().get("actor") instanceof ActorValue)
                    || !logistics && (staging || Procedure.is(job.request().request().capability()) || RecipeProduction.executable(job.request().request().capability()) || CraftingTablePlacement.is(job.request().request().capability())
                        ? !(job.request().request().arguments().get("source") instanceof ContainerValue)
                        : !(job.request().request().arguments().get("source") instanceof AreaValue))
                    || !logistics && (CraftingTablePlacement.is(job.request().request().capability()) ? !CraftingTablePlacement.valid(job.request().request()) : !(job.request().request().arguments().get("destination") instanceof ContainerValue)))
                throw new IllegalArgumentException("Bound job request");
            if(job.preparation()!=null) {
                var p=job.preparation();
                if(p.method()!=null&&!p.method().capability().equals(job.request().request().capability()))throw new IllegalArgumentException("Prepared method capability");
                for(var m:p.materials())if(!job.dependencies().contains(m.producer()) || m.quantity()>ResourceComposition.inputQuantity(job.request().request(),m.item()))throw new IllegalArgumentException("Prepared material");
            }
            if (fresh && !(RequestValidator.validate(job.request().request(), job.origin(), job.request().observation(),
                    LogisticsInvocation.catalog(PlanningGoals.catalog()),
                    new RequestEnvironment() {
                        public boolean enrolled(ActorRef actor, TrustedContext caller) { return true; }
                        public boolean loaded(Cuboid source, ObservationRef observation) { return true; }
                        public boolean available(ContainerRef target, ObservationRef observation) { return true; }
                    }) instanceof RequestValidator.Accepted)) throw new IllegalArgumentException("Malformed job bindings");
            validateGraphLoad(job.id(), rows, new HashSet<>(), 0, settings.depth(), new int[]{0}, settings.edges());
            for (UUID child : job.children())
                if (!job.dependencies().contains(child) || !job.id().equals(rows.get(child).parent())
                        || !job.origin().equals(rows.get(child).origin())) throw new IllegalArgumentException("Child linkage");
            if(staging) {
                if(job.children().size()>1 || !job.dependencies().equals(job.children()))throw new IllegalArgumentException("Bounded staging graph");
                for(UUID childId:job.children()) {
                    var child=rows.get(childId);long shortage=((IntValue)child.request().request().arguments().get("amount")).value();
                    if(shortage<1 || shortage>quantity.value() || !child.request().request().equals(BlueprintMaterials.production(job.request().request(),shortage)))
                        throw new IllegalArgumentException("Exact staging deficit child");
                }
            }
            if (job.parent() != null && (!rows.get(job.parent()).children().contains(job.id())
                    || !rows.get(job.parent()).origin().equals(job.origin()))) throw new IllegalArgumentException("Parent linkage");
            for (Attempt attempt : job.attempts()) {
                if (!attempts.add(attempt.id()) || attempt.open() && !openWorkers.add(attempt.worker().entityId()))
                    throw new IllegalArgumentException("Duplicate assignment");
                envelope(attempt.allowance(), job.allowance());
                if (logistics) {
                    var invocation = LogisticsInvocation.of(job.request().request());
                    if (!attempt.worker().equals(job.responsible()) || !attempt.executions().isEmpty()
                            || attempt.open() && invocation.recipient() != null && !openWorkers.add(invocation.recipient().entityId()))
                        throw new IllegalArgumentException("Changed logistics assignment");
                }
                var step=job.activity()==null?null:job.activity().forAttempt(attempt.id());
                var original=job.request().request();
                var expected=step!=null && step.integrated()?step.invocation():new CapabilityRequest(original.capability(),
                        withWorker(original.arguments(),attempt.worker()),original.heldTable());
                if (Procedure.is(original.capability()) && (attempt.executions().size() > 1
                        || !original.equals(attempt.bound().request())))
                    throw new IllegalArgumentException("Changed procedure binding or execution");
                if ((original.heldTable() && !attempt.worker().equals(job.responsible()))
                        || !sameBindings(attempt.bound(), new ValidatedRequest(expected,job.origin(),job.request().observation()))
                        || attempt.executions().stream().anyMatch(r -> !r.artifact().capability().equals(expected.capability())))
                    throw new IllegalArgumentException("Changed assignment bindings");
                for (var receipt : attempt.receipts()) {
                    validateReceipt(attempt, receipt);
                    if (!receipts.add(receipt.receiptId())) throw new IllegalArgumentException("Duplicate receipt ownership");
                }
                for (var receipt : attempt.resourceReceipts()) {
                    if(step==null || !step.exactChoice())validateReceipt(attempt,receipt);
                    else if(!ActivityRecipeEvidence.matches(job,attempt,step,receipt))throw new IllegalArgumentException("Foreign exact-choice evidence");
                    if (!receipts.add(receipt.receiptId())) throw new IllegalArgumentException("Duplicate resource receipt ownership");
                }
                long attributed=logistics && LogisticsRuntimeAdapter.savedSettlement(job,attempt)?quantity.value():
                        step!=null && step.exactChoice()?ActivityRecipeEvidence.quantity(job,attempt,step,attempt.resourceReceipts()):
                                quantity(attempt,attempt.receipts());
                if (attempt.credited() > attributed)
                    throw new IllegalArgumentException("Unattributed credit");
            }
            for (var entry : job.usage().entrySet())
                if (entry.getValue() > job.allowance().maximum(entry.getKey())) throw new IllegalArgumentException("Budget widened");
            var minimum = new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            for (Attempt a : job.attempts())
                a.usage().forEach((k,v) -> minimum.merge(k,v,Math::addExact));
            for (UUID child : job.children())
                rows.get(child).usage().forEach((k,v) -> minimum.merge(k,v,Math::addExact));
            for (var entry : minimum.entrySet())
                if (job.usage().getOrDefault(entry.getKey(),0L) < entry.getValue())
                    throw new IllegalArgumentException("Lost cumulative parent work");
            if (job.current() != null && job.current().open()
                    && job.state() != State.ACTIVE && job.state() != State.CANCELLING && job.state() != State.INTERRUPTED)
                throw new IllegalArgumentException("Unreconciled assignment");
            if (job.state() == State.FAILED && job.reason() == null
                    || job.state() == State.ACTIVE && (job.current() == null || !job.current().open()))
                throw new IllegalArgumentException("Job state evidence");
            long allocated = snapshot.allocations().stream().filter(a -> a.demand().equals(job.id()) && !a.material())
                    .mapToLong(Allocation::quantity).reduce(0,Math::addExact);
            if (job.state() == State.SUCCEEDED && (logistics
                    ? job.current() == null || job.current().terminal() == null
                        || job.current().terminal().status() != ExecutionStatus.SUCCEEDED
                        || !LogisticsInvocation.of(job.request().request()).mode().movesOnly() && job.current().effects() == 0
                    : staging
                    ? !job.children().stream().allMatch(childId->rows.get(childId).state()==State.SUCCEEDED)
                    : goal
                    ? !PlanningGoals.covers(job.request().request(),job.children().stream().map(childId->rows.get(childId).request().request()).toList())
                            || !job.children().stream().allMatch(childId->rows.get(childId).state()==State.SUCCEEDED)
                    : Math.addExact(job.fulfilled(),ResourceDelivery.resource(job.request().request().capability())
                            ? 0 : allocated) < quantity.value()))
                throw new IllegalArgumentException("Unattributed job success");
        }
    }
    private static void validateGraphLoad(UUID id, Map<UUID, Job> rows, Set<UUID> path, int depth, int maximum, int[] edges, int edgeLimit) {
        if (depth > maximum || !path.add(id)) throw new IllegalArgumentException("Job graph cycle/depth");
        Job job = rows.get(id);
        for (UUID dependency : job.dependencies()) {
            if (!job.origin().equals(rows.get(dependency).origin())) throw new IllegalArgumentException("Foreign dependency");
            if (edges[0] == edgeLimit) throw new IllegalArgumentException("Job graph work");
            edges[0]++;
            validateGraphLoad(dependency, rows, path, depth + 1, maximum, edges, edgeLimit);
        }
        path.remove(id);
    }
    private void thread() {
        if (Thread.currentThread() != gameThread) throw new IllegalStateException("Server thread required");
    }
}
