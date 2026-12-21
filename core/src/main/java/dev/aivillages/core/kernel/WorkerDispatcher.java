package dev.aivillages.core.kernel;

import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.util.*;
import java.util.function.LongSupplier;
import java.util.function.Predicate;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.*;

/**
 * Architecture extension 0.4. Server-thread, model-independent orchestration.
 * Jobs, citizens, claims, resolutions and execution truth remain with their owners.
 * Cursors/diagnostics are disposable; live entries only reference owner handles.
 */
public final class WorkerDispatcher {
    public static final String ARCHITECTURE_VERSION = "0.4";
    public record Settings(int jobs, int workers, int starts, int retries, int live,
                           int diagnostics, long assignmentTicks, long actionMillis) {
        public Settings {
            if (jobs < 1 || jobs > 4 || workers < 1 || workers > 3 || starts < 1 || starts > 2
                    || retries < 1 || retries > 2 || live < 1 || live > 8 || diagnostics < 1 || diagnostics > 16
                    || assignmentTicks < 1 || assignmentTicks > 1200 || actionMillis < 1 || actionMillis > 15000)
                throw new IllegalArgumentException("Finite dispatch limits");
        }
        public static Settings fixture() { return new Settings(4,3,2,2,8,16,20,10000); }
        public static Settings production() { return new Settings(4,3,2,2,8,16,1200,15000); }
    }
    /** Existing executor handles plus an explicit stopped-owner observation. */
    public interface Handle extends BootstrapController.Execution.Handle {
        boolean stopped(TrustedContext origin);
    }
    public record Start(Handle handle, Reason rejected) {
        public Start { if ((handle == null) == (rejected == null)) throw new IllegalArgumentException("Dispatch start"); }
    }
    /** Registered services share the existing dispatcher lifecycle. */
    public interface NativeLogistics {
        void step(long tick);
        boolean owns(UUID job, UUID attempt, long generation);
        void close();
    }
    private NativeLogistics logistics;
    public void nativeLogistics(NativeLogistics port) {
        checkThread();
        if (logistics != null) throw new IllegalStateException("Native logistics already attached");
        logistics = Objects.requireNonNull(port);
    }
    public void stepNativeLogistics() {
        checkThread();
        if (!closing && logistics != null) logistics.step(ticks.getAsLong());
    }
    public interface ExecutionPort {
        List<ArtifactRef> pinned(ArtifactRef artifact);
        Start start(ValidatedRequest bound, ArtifactRef artifact, UUID run,
                    Budgets.ExecutionLimits limits, Budgets.Ledger usage);
        default Start startActivity(Jobs.Job job,ValidatedRequest bound,ArtifactRef artifact,UUID run,
                                    Budgets.ExecutionLimits limits,Budgets.Ledger usage) {
            return new Start(null,Reason.UNSUPPORTED_PRIMITIVE);
        }
        default Start startAcquisition(Jobs.Job job,ValidatedRequest bound,ArtifactRef artifact,UUID run,
                                       Budgets.ExecutionLimits limits,Budgets.Ledger usage) {
            return start(bound,artifact,run,limits,usage);
        }
        default Start continueActivity(Jobs.Job job, ValidatedRequest bound, ArtifactRef artifact, UUID run,
                                       Budgets.ExecutionLimits limits, Budgets.Ledger usage) {
            return new Start(null, Reason.UNSUPPORTED_PRIMITIVE);
        }
    }
    @FunctionalInterface public interface ActivityBinding {
        Reason bind(Jobs.Job job,ValidatedRequest bound,ArtifactRef artifact,UUID run);
    }
    @FunctionalInterface public interface JobResolver {
        CapabilityResolver.Decision resolve(Jobs.Job job, ValidatedRequest request, ObservationSnapshot observation);
    }
    /** Narrow recruitment/availability port; the dispatcher still owns every selection and stop transition. */
    public interface Workers {
        boolean ready();
        CitizenRegistry.ControlPage page(TrustedContext caller, UUID after, int maximum);
        boolean controls(ActorRef actor, TrustedContext caller);
        long revision();
        /** A saved attempt already has a worker. Fresh recruitment still depends on the whole page. */
        default long continuationRevision(ActorRef worker) { return revision(); }
        CitizenRegistry.Availability availability(ActorRef actor, TrustedContext caller);
    }
    public static Workers privateWorkers(CitizenRegistry citizens) {
        Objects.requireNonNull(citizens);
        return new Workers() {
            public boolean ready() { return citizens.ready(); }
            public CitizenRegistry.ControlPage page(TrustedContext caller,UUID after,int maximum) { return citizens.controlPage(caller,after,maximum); }
            public boolean controls(ActorRef actor,TrustedContext caller) { return citizens.controls(actor,caller); }
            public long revision() { return citizens.snapshot().revision(); }
            public long continuationRevision(ActorRef worker) { return citizens.workerRevision(worker); }
            public CitizenRegistry.Availability availability(ActorRef actor,TrustedContext caller) { return citizens.query(actor.citizenId(),caller).availability(); }
        };
    }
    public interface Claims {
        default ResourceLeases.Result preflight(Jobs.Job job,ValidatedRequest proposed) {
            return new ResourceLeases.Result(ResourceLeases.Code.VALID,null,null,List.of(),0,0);
        }
        ResourceLeases.Result prepare(ValidatedRequest request, RunCorrelation run);
        ResourceLeases.Result validate(ValidatedRequest request, RunCorrelation run);
        void release(UUID run);
        boolean released(UUID run);
    }
    public static Claims leasedClaims(LeasedGateway gateway) {
        Objects.requireNonNull(gateway);
        return new Claims() {
            public ResourceLeases.Result preflight(Jobs.Job job,ValidatedRequest proposed){return gateway.preflight(job,proposed);}
            public ResourceLeases.Result prepare(ValidatedRequest request,RunCorrelation run){return gateway.prepare(request,run);}
            public ResourceLeases.Result validate(ValidatedRequest request,RunCorrelation run){return gateway.validate(request,run);}
            public void release(UUID run){gateway.releaseRun(run);}
            public boolean released(UUID run){return gateway.released(run);}
        };
    }
    public static ExecutionPort executorPort(BoundedSkillExecutor executor, ArtifactCatalog catalog) {
        return executorPort(executor,catalog,(job,bound,artifact,run)->Reason.UNSUPPORTED_PRIMITIVE);
    }
    public static ExecutionPort executorPort(BoundedSkillExecutor executor, ArtifactCatalog catalog,ActivityBinding activity) {
        return executorPort(executor, catalog, activity, (job, bound, artifact, run) -> Reason.UNSUPPORTED_PRIMITIVE);
    }
    public static ExecutionPort executorPort(BoundedSkillExecutor executor, ArtifactCatalog catalog,
                                             ActivityBinding activity, ActivityBinding continuation) {
        Objects.requireNonNull(executor);Objects.requireNonNull(catalog);
        Objects.requireNonNull(activity); Objects.requireNonNull(continuation);
        return new ExecutionPort() {
            public List<ArtifactRef> pinned(ArtifactRef ref){return JobArtifactPins.closure(catalog.find(ref).orElseThrow(),catalog);}
            public Start start(ValidatedRequest bound,ArtifactRef ref,UUID id,Budgets.ExecutionLimits limits,Budgets.Ledger usage) {
                return handle(executor.startAdmitted(bound,ref,new RunCorrelation(id,ref,null),limits,usage));
            }
            public Start startActivity(Jobs.Job job,ValidatedRequest bound,ArtifactRef ref,UUID id,
                                       Budgets.ExecutionLimits limits,Budgets.Ledger usage) {
                Reason refused=activity.bind(job,bound,ref,id);
                if(refused!=null)return new Start(null,refused);
                if(job.activity().current().exactChoice())
                    return handle(executor.startAdmittedActivity(bound,ref,new RunCorrelation(id,ref,null),limits,usage,job));
                return start(bound,ref,id,limits,usage);
            }
            public Start startAcquisition(Jobs.Job job,ValidatedRequest bound,ArtifactRef ref,UUID id,
                                          Budgets.ExecutionLimits limits,Budgets.Ledger usage) {
                return handle(executor.startAdmittedActivity(bound,ref,new RunCorrelation(id,ref,null),limits,usage,job));
            }
            public Start continueActivity(Jobs.Job job, ValidatedRequest bound, ArtifactRef ref, UUID id,
                                          Budgets.ExecutionLimits limits, Budgets.Ledger usage) {
                Reason refused = continuation.bind(job, bound, ref, id);
                if (refused != null) {
                    if (Boolean.getBoolean("cognitivecraft.gametest.trace"))
                        System.out.println("DISPATCH_CONTINUATION_BIND job="+job.id()+" run="+id+" reason="+refused);
                    return new Start(null, refused);
                }
                return handle(executor.continueAdmittedActivity(bound, ref, new RunCorrelation(id, ref, null), limits, usage, job));
            }
            private Start handle(BoundedSkillExecutor.Start started) {
                if(started instanceof BoundedSkillExecutor.Rejected rejected)return new Start(null,rejected.reason());
                var run=((BoundedSkillExecutor.Started)started).run();
                return new Start(new Handle() {
                    public BoundedSkillExecutor.Progress tick(TrustedContext owner){return run.tick(owner);}
                    public BoundedSkillExecutor.Progress progress(TrustedContext owner){return run.progress(owner);}
                    public BoundedSkillExecutor.Progress cancel(TrustedContext owner){return run.cancel(owner);}
                    public BoundedSkillExecutor.Progress interrupt(TrustedContext owner){return run.interrupt(owner);}
                    public boolean stopped(TrustedContext owner){return run.stopped(owner);}
                },null);
            }
        };
    }
    public enum Code { SELECTED, ASSIGNED, STARTED, BLOCKED, DEFERRED, STOPPING, OBSERVED }
    public record Decision(UUID job, ActorRef worker, Code code, Resolution routing, Reason reason,
                           List<CapabilityResolver.CandidateEvidence> alternatives, String tieBreak) {
        public Decision {
            Objects.requireNonNull(job);Objects.requireNonNull(code);alternatives=List.copyOf(alternatives);
            if(alternatives.size()>64 || tieBreak==null || tieBreak.length()>128)throw new IllegalArgumentException("Bounded dispatch evidence");
        }
    }
    public record Slice(List<Decision> decisions, int jobsInspected, int workersInspected,
                        int resolutions, int starts, int retries) {
        public Slice { decisions=List.copyOf(decisions); }
    }
    private enum Phase { CHARGED, READYING, ASSIGNING, CLAIMING, RUNNING, STOPPING, PUBLISHING, RECONCILING }
    private static final class Cursor { UUID job, worker, monitor; int scannedWorkers; }
    private static final class Live {
        boolean lifecycleLost;
        final UUID job, run;
        final TrustedContext origin;
        final ActorRef worker;
        final long citizenRevision, expires;
        final ArtifactRef artifact;
        final List<ArtifactRef> pinned;
        final CapabilityResolver.Decision resolution;
        final boolean continuation;
        Jobs.Guard expected;
        Phase phase=Phase.CHARGED;
        long generation;
        ValidatedRequest bound;
        Budgets.Ledger usage;
        Handle handle;
        Jobs.Report report;
        Reason failure;
        boolean cancel, released;
        Live(Jobs.Job job, ActorRef worker, long citizenRevision, long expires,
             CapabilityResolver.Decision resolution, List<ArtifactRef> pinned, Jobs.Guard expected) {
            this.job=job.id();origin=job.origin();this.worker=worker;this.citizenRevision=citizenRevision;
            this.expires=expires;this.resolution=resolution;artifact=resolution.routing().artifact();
            this.pinned=List.copyOf(pinned);this.expected=expected;
            run=UUID.nameUUIDFromBytes((job.id()+":"+(job.generation()+1)+":"+worker.citizenId()).getBytes(StandardCharsets.UTF_8));
            continuation = false;
        }
        Live(Jobs.Job job, long citizenRevision, long expires) {
            var attempt = job.current();
            var execution = attempt.executions().getFirst();
            this.job = job.id(); origin = job.origin(); worker = attempt.worker();
            this.citizenRevision = citizenRevision; this.expires = expires;
            artifact = execution.artifact(); pinned = execution.pinned(); run = execution.runId();
            resolution = null; continuation = true; generation = attempt.generation();
            bound = attempt.bound(); expected = job.guard(); phase = Phase.ASSIGNING;
        }
        RunCorrelation correlation(){return new RunCorrelation(run,artifact,null);}
    }
    private final JobLifecycleStore jobs;
    private final Workers workerAccess;
    private final BootstrapController.Observer observer;
    private final BootstrapController.Resolver resolver;
    private JobResolver jobResolver;
    private final ExecutionPort execution;
    private final Claims claims;
    private final Predicate<Jobs.Job> accepts;
    private final Clock clock;
    private final LongSupplier ticks;
    private final Settings settings;
    private final Thread thread=Thread.currentThread();
    private final Map<TrustedContext,Cursor> cursors=new LinkedHashMap<>();
    private final Map<UUID,Live> live=new LinkedHashMap<>();
    private record ResumedPrefix(UUID attempt, long effects) { }
    private final Map<UUID, ResumedPrefix> resumed = new HashMap<>();
    private final Map<UUID,List<Decision>> diagnostics=new LinkedHashMap<>();
    private long lastTick=-1;
    private boolean closing;
    private static final class Work { int jobs,workers,resolutions,starts,retries; final List<Decision> decisions=new ArrayList<>(); }
    public WorkerDispatcher(JobLifecycleStore jobs, CitizenRegistry citizens,
                            BootstrapController.Observer observer, BootstrapController.Resolver resolver,
                            ExecutionPort execution, Claims claims, Predicate<Jobs.Job> accepts,
                            Clock clock, LongSupplier ticks, Settings settings) {
        this(jobs,privateWorkers(citizens),observer,resolver,execution,claims,accepts,clock,ticks,settings);
    }
    public WorkerDispatcher(JobLifecycleStore jobs, Workers workers,
                            BootstrapController.Observer observer, BootstrapController.Resolver resolver,
                            ExecutionPort execution, Claims claims, Predicate<Jobs.Job> accepts,
                            Clock clock, LongSupplier ticks, Settings settings) {
        this.jobs=Objects.requireNonNull(jobs);this.workerAccess=Objects.requireNonNull(workers);
        this.observer=Objects.requireNonNull(observer);this.resolver=Objects.requireNonNull(resolver);
        this.execution=Objects.requireNonNull(execution);this.claims=Objects.requireNonNull(claims);
        this.jobResolver=(job,request,observation)->resolver.resolve(request,observation);
        this.accepts=Objects.requireNonNull(accepts);this.clock=Objects.requireNonNull(clock);
        this.ticks=Objects.requireNonNull(ticks);this.settings=Objects.requireNonNull(settings);
    }
    public Settings settings(){return settings;}
    /** Owner composition only; dispatch still owns assignments, attempts, limits and claims. */
    public void jobResolver(JobResolver policy){checkThread();jobResolver=Objects.requireNonNull(policy);}
    public List<Decision> diagnostics(UUID id,TrustedContext caller) {
        checkThread();Jobs.Job job=jobs.query(id,caller);
        if(!job.origin().equals(caller))throw new SecurityException("Private dispatch diagnostics");
        return diagnostics.getOrDefault(id,List.of());
    }
    public void clearPolicyCache(){checkThread();cursors.clear();diagnostics.clear();}
    /** Read-only current-process ownership, including a stopping executor/claim handle. */
    public boolean ownsAttempt(UUID job, UUID attempt, long generation) {
        checkThread();
        Live holder = live.get(job);
        return holder != null && holder.generation == generation && holder.run.equals(attempt)
                || logistics != null && logistics.owns(job, attempt, generation);
    }
    /** Same read-only check when the caller already has the authoritative immutable row. */
    public boolean ownsAttempt(Jobs.Job job) {
        checkThread();
        return job.current() != null && ownsAttempt(job.id(),job.current().id(),job.generation());
    }
    /** Called by the recovery owner with the original, registered native saved-prefix proof. */
    public boolean continueActivity(Jobs.Job job, Jobs.StoppedEvidence evidence) {
        checkThread();
        var step = job.activity() == null ? null : job.activity().current();
        var attempt = job.current();
        var previous = resumed.get(job.id());
        var report = evidence.observation().report();
        if (closing || !accepts.test(job) || step == null || !step.integrated() || step.assignmentExpiresTick() == null
                || attempt == null || attempt.executions().size() != 1 || !attempt.executions().getFirst().runId().equals(attempt.id())
                || evidence.observation().kind() != Jobs.StoppedKind.CONTINUABLE || live.containsKey(job.id())
                || live.size() >= settings.live() || !jobs.ready() || !workerAccess.ready()
                || !workerAccess.controls(attempt.worker(), job.origin())
                || previous != null && previous.attempt().equals(attempt.id()) && previous.effects() >= report.effects()) return false;
        if (workerAccess.availability(attempt.worker(), job.origin()) != CitizenRegistry.Availability.LOADED
                || !execution.pinned(step.artifact()).equals(attempt.executions().getFirst().pinned())) return false;
        resumed.keySet().removeIf(id -> jobs.snapshot().jobs().stream().noneMatch(row -> id.equals(row.id())
                && row.current() != null && row.current().open()));
        var holder = new Live(job, workerAccess.continuationRevision(attempt.worker()), step.assignmentExpiresTick());
        var change = jobs.continueStopped(job.id(), job.guard(), evidence, ticks.getAsLong(), job.origin());
        if (!change.accepted()) return false;
        resumed.put(job.id(), new ResumedPrefix(attempt.id(), report.effects()));
        live.put(job.id(), holder);
        return true;
    }
    /** Shutdown stops executor-owned work; durable unfinished records remain interrupted on reload. */
    public void close() {
        checkThread();
        closing=true;
        if (logistics != null) logistics.close();
        for(Live l:live.values()) {
            if(l.handle!=null)l.handle.interrupt(l.origin);
            if(l.handle==null||l.handle.stopped(l.origin))claims.release(l.run);
        }
    }

    public Slice step(TrustedContext caller) {
        checkThread();var work=new Work();long tick=ticks.getAsLong();
        if(caller==null || !caller.scope().worldId().equals(jobs.snapshot().worldId()))throw new SecurityException("Dispatch scope");
        // A caller cannot reset the per-tick slice by repeatedly invoking this entry point.
        if(tick<=lastTick)return slice(work);
        lastTick=tick;
        if(!cursors.containsKey(caller)&&cursors.size()==64)return slice(work);
        Cursor cursor=cursors.computeIfAbsent(caller,ignored->new Cursor());
        List<Live> active=live.values().stream().filter(l->l.origin.equals(caller))
                .sorted(Comparator.comparing(l->l.job.toString())).toList();
        int monitorBudget=Math.min(active.size(),Math.max(1,settings.jobs()/2));
        int start=0;
        if(cursor.monitor!=null)while(start<active.size()&&active.get(start).job.toString().compareTo(cursor.monitor.toString())<=0)start++;
        for(int n=0;n<monitorBudget;n++) {
            Live l=active.get((start+n)%active.size());work.jobs++;cursor.monitor=l.job;
            advance(l,work,tick);
        }
        if(closing || !jobs.ready() || !workerAccess.ready() || live.size()>=settings.live() || work.jobs==settings.jobs())return slice(work);
        var page=jobs.dispatchPage(caller,cursor.job,settings.jobs()-work.jobs);
        var workers=workerAccess.page(caller,cursor.worker,settings.workers());
        work.workers=workers.citizens().size();
        if(!workers.citizens().isEmpty())cursor.worker=workers.citizens().getLast().actor().citizenId();
        cursor.scannedWorkers+=workers.citizens().size();
        UUID examined=cursor.job;
        for(Jobs.Job job:page.jobs()) {
            examined=job.id();
            work.jobs++;
            if(!accepts.test(job) || live.containsKey(job.id()) || !dispatchable(job) || !jobs.materialReady(job))continue;
            Decision last=new Decision(job.id(),null,Code.BLOCKED,null,Reason.ACTOR_UNAVAILABLE,List.of(),"UUID circular order");
            CapabilityResolver.Decision chosen=null;ActorRef selected=null;
            boolean staleExactPreparation=false;
            for(var address:workers.citizens()) {
                ActorRef actor=address.actor();
                if(address.availability()!=CitizenRegistry.Availability.LOADED || !workerAccess.controls(actor,job.origin())
                        || !jobs.workerAvailable(actor,job.origin())) {
                    last=new Decision(job.id(),actor,Code.BLOCKED,null,
                            address.availability()==CitizenRegistry.Availability.UNKNOWN?Reason.STALE_OBSERVATION:Reason.ACTOR_UNAVAILABLE,
                            List.of(),"UUID circular order");continue;
                }
                try {
                    ValidatedRequest proposed=jobs.bindWorker(job.id(),job.guard(),actor,job.origin());
                    var snapshot=observer.capture(proposed.request(),actor);
                    var bound=new ValidatedRequest(proposed.request(),job.origin(),snapshot.reference());
                    var decision=jobResolver.resolve(job,bound,snapshot);work.resolutions++;
                    last=decision(job,actor,Code.BLOCKED,decision,decision.routing().reason());
                    if(job.activity()!=null && job.activity().current().exactChoice() && actor.equals(job.responsible())
                            && decision.routing().reason()==Reason.STALE_OBSERVATION)staleExactPreparation=true;
                    if(decision.routing().status()==ResolutionStatus.RESOLVED) {
                        if(job.activity()!=null && !job.activity().current().artifact().equals(decision.routing().artifact())){last=decision(job,actor,Code.BLOCKED,decision,Reason.STALE_OBSERVATION);continue;}
                        if(job.preparation()!=null && !job.preparation().method().equals(decision.routing().artifact())) {last=decision(job,actor,Code.BLOCKED,decision,Reason.STALE_OBSERVATION);continue;}
                        var available=claims.preflight(job,bound);
                        if(available.usable()){chosen=decision;selected=actor;break;}
                        last=decision(job,actor,Code.BLOCKED,decision,available.reason()==null?Reason.TARGET_UNAVAILABLE:available.reason());
                    }
                }catch(SecurityException denied){last=new Decision(job.id(),actor,Code.BLOCKED,null,Reason.AUTHORITY_DENIED,List.of(),"UUID circular order");}
                catch(RuntimeException unavailable){last=new Decision(job.id(),actor,Code.BLOCKED,null,Reason.STORAGE_UNAVAILABLE,List.of(),"UUID circular order");}
            }
            remember(last,work);
            if(chosen==null && cursor.scannedWorkers<workers.total())
                remember(new Decision(job.id(),last.worker(),Code.DEFERRED,last.routing(),last.reason(),
                        last.alternatives(),"UUID worker page; remaining controlled workers deferred to the next bounded slice"),work);
            if(chosen==null && staleExactPreparation && job.state()==Jobs.State.READY) {
                // A prepared recipe no longer matches native stock. Keep its exact plan and
                // deadline under the original Job, without starting an attempt against stale input.
                jobs.transition(job.id(),job.guard(),Jobs.State.WAITING,Reason.STALE_OBSERVATION,job.origin());
                break;
            }
            // Charge reconsideration through the actual job owner. No retry replenishes this allowance.
            var charged=jobs.charge(job.id(),job.guard(),Map.of(Budgets.Kind.INSTRUCTIONS,1L),job.origin());
            if(!charged.accepted()) { remember(new Decision(job.id(),selected,Code.DEFERRED,last.routing(),charged.reason(),last.alternatives(),last.tieBreak()),work);continue; }
            if(chosen!=null) {
                try {
                    var l=new Live(job,selected,workers.revision(),Math.addExact(tick,settings.assignmentTicks()),chosen,
                            execution.pinned(chosen.routing().artifact()),charged.job().guard());
                    live.put(job.id(),l);
                    remember(decision(job,selected,Code.SELECTED,chosen,null),work);
                    cursor.job=job.id();cursor.scannedWorkers=0;cursor.worker=selected.citizenId();
                }catch(RuntimeException invalid){remember(new Decision(job.id(),selected,Code.BLOCKED,last.routing(),Reason.ARTIFACT_INVALID,last.alternatives(),last.tieBreak()),work);}
            }
            // One job-owner publication is outstanding; never spin on a pending acknowledgement.
            break;
        }
        if(cursor.scannedWorkers>=workers.total() && !page.jobs().isEmpty()) {
            cursor.job=examined;cursor.scannedWorkers=0;
        }
        return slice(work);
    }
    private boolean dispatchable(Jobs.Job j) {
        return (j.state()==Jobs.State.READY || j.state()==Jobs.State.WAITING && j.dependencies().isEmpty())
                && (j.activity()==null || j.activity().current()!=null && j.activity().current().attempt()==null)
                && (j.current()==null || !j.current().open()) && clock.millis()<=j.allowance().deadlineEpochMillis()
                && j.attempts().size()<jobs.settings().attempts();
    }
    private boolean workerCurrent(Live l,boolean generation) {
        if(!workerAccess.controls(l.worker,l.origin))return false;
        if (generation) {
            long current = l.continuation ? workerAccess.continuationRevision(l.worker) : workerAccess.revision();
            if (current != l.citizenRevision) return false;
        }
        try { return workerAccess.availability(l.worker,l.origin)==CitizenRegistry.Availability.LOADED; }
        catch(SecurityException denied){return false;}
    }
    /** Only matching immutable actor handles are stopped; other assignments keep their claims. */
    public boolean interruptActor(ActorRef actor) {
        checkThread(); boolean stopped = true;
        for (Live l : live.values()) if (l.worker.equals(actor)) {
            stopped = false; l.lifecycleLost = true;
            if (l.phase == Phase.PUBLISHING || l.phase == Phase.RECONCILING) continue;
            stop(l, Reason.INTERRUPTED, false);
            if (l.handle != null) {
                if (l.cancel) l.handle.cancel(l.origin); else l.handle.interrupt(l.origin);
            }
        }
        return stopped;
    }
    private void advance(Live l,Work work,long tick) {
        Jobs.Job job;
        try { job=jobs.query(l.job,l.origin); }
        catch(SecurityException revoked){
            stop(l,Reason.AUTHORITY_DENIED,false);
            if(l.handle!=null)l.handle.interrupt(l.origin);
            if(l.handle==null||l.handle.stopped(l.origin))claims.release(l.run);
            return;
        }
        if(l.generation==0) {
            if(!jobs.ready())return;
            if(!job.guard().equals(l.expected) || !dispatchable(job) || tick>=l.expires || !workerCurrent(l,true)) {
                remember(decision(job,l.worker,Code.BLOCKED,l.resolution,Reason.STALE_OBSERVATION),work);live.remove(l.job);return;
            }
            if(job.state()==Jobs.State.WAITING) {
                var change=jobs.transition(job.id(),job.guard(),Jobs.State.READY,null,l.origin);
                if(change.accepted()){l.expected=change.job().guard();l.phase=Phase.READYING;}else live.remove(l.job);
                return;
            }
            try {
                var allowance=jobs.remainingAllowance(job.id(),l.origin);
                if(job.activity()!=null) {
                    var cap=job.activity().current().allowance();var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
                    for(var kind:Budgets.Kind.values())maxima.put(kind,Math.min(cap.maximum(kind),allowance.maximum(kind)));
                    allowance=new Budgets.Limits(maxima,Math.min(cap.deadlineEpochMillis(),allowance.deadlineEpochMillis()));
                }
                if(job.preparation()!=null) {
                    var cap=OakLogDelivery.executionLimits(clock.millis()).total();var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
                    for(var kind:Budgets.Kind.values())maxima.put(kind,Math.min(cap.maximum(kind),allowance.maximum(kind)));
                    allowance=new Budgets.Limits(maxima,Math.min(cap.deadlineEpochMillis(),allowance.deadlineEpochMillis()));
                }
                Long expires=job.activity()!=null && job.activity().production()!=null && job.activity().current().integrated()?l.expires:null;
                var change=jobs.assign(job.id(),job.guard(),l.run,l.worker,l.artifact,l.pinned,allowance,expires,l.origin);
                if(!change.accepted()){remember(decision(job,l.worker,Code.BLOCKED,l.resolution,change.reason()),work);live.remove(l.job);return;}
                l.generation=change.job().generation();l.phase=Phase.ASSIGNING;
            }catch(RuntimeException invalid){remember(decision(job,l.worker,Code.BLOCKED,l.resolution,Reason.BUDGET_EXHAUSTED),work);live.remove(l.job);}
            return;
        }
        // The owner snapshot still contains the previous generation until the assignment write is acknowledged.
        // This is pending publication, not a stale completion or permission to abandon the live proposal.
        if(l.phase==Phase.ASSIGNING&&!jobs.ready())return;
        Jobs.Attempt attempt=job.current();
        if(attempt==null || attempt.generation()!=l.generation || !attempt.id().equals(l.run)) {
            // A stale handle cannot tick, credit, or release the replacement assignment's claims.
            stop(l,Reason.INTERRUPTED,false);if(l.handle==null||l.handle.stopped(l.origin)){claims.release(l.run);if(claims.released(l.run))live.remove(l.job);}return;
        }
        if(l.phase==Phase.PUBLISHING || l.phase==Phase.RECONCILING) {
            if(!jobs.ready())return;
            if(l.lifecycleLost && attempt.terminal()!=null) { live.remove(l.job); return; }
            if(l.phase==Phase.RECONCILING){if(!attempt.open())live.remove(l.job);return;}
            if(attempt.terminal()==null)return;
            if(job.state()==Jobs.State.INTERRUPTED && attempt.uncertain()) {
                var step=job.activity()==null?null:job.activity().forAttempt(attempt.id());
                if(step!=null && step.journaledProduction()){live.remove(l.job);return;}
                var change=jobs.reconcile(job.id(),job.guard(),l.report,true,l.origin);
                if(change.accepted())l.phase=Phase.RECONCILING;
            }else live.remove(l.job);
            return;
        }
        boolean cancelled=job.state()==Jobs.State.CANCELLING || job.state()==Jobs.State.CANCELLED;
        boolean workerLost=!workerCurrent(l,false);
        boolean controlLost=!workerLost && !jobs.mayControl(job.id(),l.generation,l.origin);
        boolean lost=workerLost || controlLost;
        boolean storageLost=jobs.unavailableReason()==Reason.STORAGE_UNAVAILABLE;
        if(closing || storageLost || cancelled || lost || tick>=l.expires || clock.millis()>attempt.allowance().deadlineEpochMillis())
            stop(l,cancelled?Reason.CANCELLED:storageLost?Reason.STORAGE_UNAVAILABLE:lost?Reason.ACTOR_UNAVAILABLE:Reason.ACTION_TIMEOUT,cancelled,
                    closing?"shutdown":storageLost?"job-storage":cancelled?"job-cancelled":workerLost?"worker-current":controlLost?"job-control":tick>=l.expires?"assignment-ticks":"assignment-deadline");
        if(l.phase!=Phase.STOPPING) {
            if(!jobs.ready())return;
            if(l.bound==null) {
                try {
                    var observed=observer.capture(attempt.bound().request(),l.worker);
                    l.bound=new ValidatedRequest(attempt.bound().request(),l.origin,observed.reference());
                    var checked=jobResolver.resolve(job,l.bound,observed);work.resolutions++;
                    if(checked.routing().status()!=ResolutionStatus.RESOLVED || !l.artifact.equals(checked.routing().artifact())) {
                        remember(decision(job,l.worker,Code.BLOCKED,checked,checked.routing().reason()),work);
                        stop(l,checked.routing().reason()==null?Reason.STALE_OBSERVATION:checked.routing().reason(),false);
                    }else l.phase=Phase.CLAIMING;
                }catch(SecurityException denied){stop(l,Reason.AUTHORITY_DENIED,false);}
                catch(RuntimeException unavailable){stop(l,Reason.STALE_OBSERVATION,false);}
            }
            if(l.phase!=Phase.STOPPING) {
                ResourceLeases.Result resource;
                try {
                    resource=l.handle==null?claims.prepare(l.bound,l.correlation()):claims.validate(l.bound,l.correlation());
                    if(resource.usable()&&l.handle==null)resource=claims.validate(l.bound,l.correlation());
                }
                catch(RuntimeException unavailable){resource=new ResourceLeases.Result(ResourceLeases.Code.REJECTED,Reason.AUTHORITY_DENIED,null,List.of(),0,0);}
                if(!resource.usable()) {
                    if(resource.code()==ResourceLeases.Code.PENDING && resource.reason()==null)return;
                    stop(l,resource.reason()==null?Reason.TARGET_UNAVAILABLE:resource.reason(),false,"claims-"+resource.code());
                    remember(decision(job,l.worker,Code.BLOCKED,l.resolution,l.failure),work);
                }else if(l.handle==null && work.starts<settings.starts()) {
                    // Current worker/control and lease state have just been rechecked after both acknowledgements.
                    if(!workerCurrent(l,true))stop(l,Reason.STALE_OBSERVATION,false,"worker-at-start");
                    else {
                        Start started;
                        try {
                            l.usage=new Budgets.Ledger(attempt.allowance(),clock);
                            if (l.continuation) l.usage.debit(attempt.usage());
                            var limits=new Budgets.ExecutionLimits(attempt.allowance(),settings.actionMillis());
                            var step=job.activity()==null?null:job.activity().current();
                            started=l.continuation ? execution.continueActivity(job,l.bound,l.artifact,l.run,limits,l.usage)
                                    : step!=null && step.journaledProduction()
                                    ?execution.startActivity(job,l.bound,l.artifact,l.run,limits,l.usage)
                                    : step!=null && step.integrated() && LogAcquisition.is(l.bound.request().capability())
                                    ?execution.startAcquisition(job,l.bound,l.artifact,l.run,limits,l.usage)
                                    :execution.start(l.bound,l.artifact,l.run,limits,l.usage);
                        }
                        catch(RuntimeException failed){started=new Start(null,Reason.ACTION_FAILED);}
                        if(started.handle()==null)stop(l,started.rejected(),false,l.continuation?"continuation-start":"execution-start");
                        else { l.handle=started.handle();l.phase=Phase.RUNNING;work.starts++;remember(decision(job,l.worker,Code.STARTED,l.resolution,null),work); }
                    }
                    return;
                }else if(l.handle==null) {
                    remember(decision(job,l.worker,Code.DEFERRED,l.resolution,Reason.BUDGET_EXHAUSTED),work);
                    return;
                }
            }
        }
        BoundedSkillExecutor.Progress progress=null;
        if(l.handle!=null) {
            progress=l.phase==Phase.STOPPING?(l.cancel?l.handle.cancel(l.origin):l.handle.interrupt(l.origin)):l.handle.tick(l.origin);
            if(!progress.summary().runId().equals(l.run) || !progress.summary().artifact().equals(l.artifact)
                    || !new HashSet<>(progress.summary().pinned()).equals(new HashSet<>(l.pinned))) {
                stop(l,Reason.STALE_OBSERVATION,false);return;
            }
            if(progress.summary().outcome()==null) {
                preserveProgress(l,job,attempt,progress.summary());
                return;
            }
            // Terminal execution must never reacquire claims while an asynchronous release is pending.
            l.phase=Phase.STOPPING;
            if(!l.handle.stopped(l.origin)){preserveProgress(l,job,attempt,progress.summary());return;}
        }else if(l.phase!=Phase.STOPPING)return;
        if(!l.released){claims.release(l.run);l.released=true;}
        // Release acknowledgements are part of confirmed disposition, never presumed from a notification.
        if(!claims.released(l.run)){claims.release(l.run);return;}
        if(!jobs.ready())return;
        if(progress!=null) {
            var summary=progress.summary();
            l.report=new Jobs.Report(l.run,l.generation,summary.committedEffects(),summary.usage(),summary.receipts(),summary.outcome(),summary.resourceReceipts());
        }else {
            ExecutionStatus status=l.cancel?ExecutionStatus.CANCELLED:
                    l.failure==Reason.INTERRUPTED || l.failure==Reason.ACTOR_UNAVAILABLE || l.failure==Reason.ACTION_TIMEOUT || l.failure==Reason.STALE_OBSERVATION
                            ?ExecutionStatus.INTERRUPTED:ExecutionStatus.BLOCKED;
            Reason reason=status==ExecutionStatus.INTERRUPTED?Reason.INTERRUPTED:status==ExecutionStatus.CANCELLED?Reason.CANCELLED:l.failure;
            if (l.continuation) {
                if (!l.cancel) { status = ExecutionStatus.INTERRUPTED; reason = Reason.INTERRUPTED; }
                l.report = new Jobs.Report(l.run, l.generation, attempt.effects(), attempt.usage(), attempt.receipts(),
                        new Outcomes.Execution(status, reason, attempt.effects(), null), attempt.resourceReceipts());
            } else l.report=new Jobs.Report(l.run,l.generation,0,Map.of(),List.of(),new Outcomes.Execution(status,reason,0,null));
        }
        var change=jobs.recordExecutionResult(job.id(),job.guard(),l.report,l.origin);
        if(change.accepted()){l.phase=Phase.PUBLISHING;remember(decision(job,l.worker,Code.OBSERVED,l.resolution,l.failure),work);}
    }
    private void preserveProgress(Live l,Jobs.Job job,Jobs.Attempt attempt,BoundedSkillExecutor.Summary summary) {
        if(jobs.ready()&&(summary.committedEffects()!=attempt.effects()||!summary.usage().equals(attempt.usage())
                ||!summary.receipts().equals(attempt.receipts()) || !summary.resourceReceipts().equals(attempt.resourceReceipts())))
            jobs.recordExecutionResult(job.id(),job.guard(),new Jobs.Report(l.run,l.generation,summary.committedEffects(),
                    summary.usage(),summary.receipts(),null,summary.resourceReceipts()),l.origin);
    }
    private void stop(Live l,Reason reason,boolean cancel){stop(l,reason,cancel,"execution");}
    private void stop(Live l,Reason reason,boolean cancel,String guard){
        if(l.phase!=Phase.STOPPING && Boolean.getBoolean("cognitivecraft.gametest.trace"))
            System.out.println("DISPATCH_STOP job="+l.job+" run="+l.run+" actor="+l.worker.entityId()
                    +" phase="+l.phase+" guard="+guard+" reason="+reason+" tick="+ticks.getAsLong()+" expires="+l.expires);
        l.failure=reason;l.cancel|=cancel;l.phase=Phase.STOPPING;
    }
    private Decision decision(Jobs.Job j,ActorRef a,Code code,CapabilityResolver.Decision d,Reason reason) {
        if (d == null) return new Decision(j.id(), a, code, null, reason, List.of(), "Original saved assignment");
        return new Decision(j.id(),a,code,d.routing(),reason,d.candidates(),"UUID circular order; artifact="+(d.routing().artifact()==null?"none":d.routing().artifact().sha256()));
    }
    private void remember(Decision d,Work work) {
        if(work.decisions.size()<settings.diagnostics())work.decisions.add(d);
        // The existing job quota bounds keys; replacement bounds histories and bytes by resolver evidence limits.
        if(!diagnostics.containsKey(d.job())&&diagnostics.size()==jobs.settings().total())return;
        diagnostics.put(d.job(),List.of(d));
    }
    private Slice slice(Work w){return new Slice(w.decisions,w.jobs,w.workers,w.resolutions,w.starts,w.retries);}
    /** Finite non-replenishing fixture: one-tick acknowledgements, one-tick known executions, no blockers. */
    public static int fairnessBound(int jobs,int workers,Settings settings) {
        if(jobs<1||jobs>64||workers<1||workers>64)throw new IllegalArgumentException("Fairness cohort");
        return Math.multiplyExact(jobs,Math.multiplyExact((workers+settings.workers()-1)/settings.workers()+1,
                8+2*((settings.live()+Math.max(1,settings.jobs()/2)-1)/Math.max(1,settings.jobs()/2))));
    }
    private void checkThread(){if(Thread.currentThread()!=thread)throw new IllegalStateException("Dispatcher game thread");}
}
