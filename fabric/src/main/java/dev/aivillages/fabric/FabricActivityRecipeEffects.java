package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.InstalledCraft;
import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.CraftingTablePlacement;
import dev.aivillages.core.kernel.JobLeaseOwners;
import dev.aivillages.core.kernel.JobLifecycleStore;
import dev.aivillages.core.kernel.JobHistory;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.Outcomes.Execution;
import dev.aivillages.core.kernel.Outcomes.ExecutionStatus;
import dev.aivillages.core.kernel.Outcomes.Reason;
import dev.aivillages.core.kernel.PlacementTransaction;
import dev.aivillages.core.kernel.RecipeTransaction.*;
import dev.aivillages.core.kernel.RequestCodec;
import dev.aivillages.core.kernel.ResourceDelivery;
import dev.aivillages.core.kernel.ResourceDelivery.Stage;
import dev.aivillages.core.kernel.ResourceLeaseService;
import dev.aivillages.core.kernel.ResourceLeases;
import dev.aivillages.core.kernel.SurvivalGateway;
import dev.aivillages.core.kernel.SurvivalGateway.ExactRecipeResult;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.production.RecipeSources;
import dev.aivillages.core.kernel.runtime.activity.ActivityRecipeEvidence;
import dev.aivillages.core.kernel.runtime.activity.ActivityPayload;
import dev.aivillages.core.kernel.runtime.evidence.LiveAttemptAuthority;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit.Marker;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit.MarkerPhase;
import dev.aivillages.core.kernel.runtime.evidence.NativeRecipeJournal;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.Executor;
import java.util.function.BiPredicate;
import net.minecraft.core.BlockPos;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import static dev.aivillages.core.kernel.RecipeTransaction.fingerprint;

/** Native phase wrapper inside the same admitted interpreter, gateway and Jobs attempt. */
final class FabricActivityRecipeEffects implements SurvivalGateway.ExactRecipeEffects {
    private static final List<Stage> PHASES=List.of(Stage.WITHDRAW,Stage.CRAFT,Stage.DEPOSIT);
    private static final List<Stage> PLACEMENT=List.of(Stage.WITHDRAW,Stage.PLACE);
    private static final int MAX_LIVE=8;
    private final FabricGatewayWorld world;
    private final JobLifecycleStore jobs;
    private final JobHistory history;
    private final ResourceLeaseService leases;
    private final NativeRecipeJournal journal;
    private final AuthorityPolicy authority;
    private final BiPredicate<Jobs.Job,ContainerRef> assistedWithdrawal;
    private final java.util.function.Predicate<Jobs.Job> registeredStorageCurrent;
    private final Clock clock;
    private final Executor writer;
    private final FabricRecipeParticipants participants;
    private final FabricPlacementParticipant blocks;
    private final Map<UUID,Run> live=new HashMap<>();
    private final HashSet<UUID> appliedHere=new HashSet<>();
    private final Map<UUID,List<NativeRecipeJournal.Entry>> resumedPrefixes=new HashMap<>();
    // Only tokens from the bounded native journal can enter this process-local cache.
    private final Map<UUID,AcceptedReceipt> acceptedReceipts = new HashMap<>();

    private record AcceptedReceipt(Jobs.Job owner, NativeRecipeJournal.Entry evidence) {}

    private static final class Run {
        final UUID root,step,attempt;
        final long generation;
        final ValidatedRequest bound,exact;
        final RunCorrelation correlation;
        final ActorRef actor;
        final RecipeChoice choice;
        final RecipeSources sources;
        final boolean separateSticks;
        final ContainerRef destination;
        final FacilityRef site;
        final String digest;
        int observedPhases;
        boolean observed;
        NativeRecipeJournal.Entry savedCraft;
        List<NativeRecipeJournal.Entry> savedPrefix=List.of();
        FabricConcreteRecipeChoices.Context context;
        PlacementTransaction.Preflight placement;
        String placementCustody,placementSource;
        Pending pending;
        Run(Jobs.Job job,ValidatedRequest bound,ValidatedRequest exact,RunCorrelation correlation,RecipeChoice choice) {
            root=job.id(); step=job.activity()==null ? correlation.runId() : job.activity().current().id(); attempt=job.current().id(); generation=job.current().generation();
            this.bound=bound; this.exact=exact; this.correlation=correlation; this.choice=choice;
            actor=job.current().worker(); sources=choice==null?RecipeSources.single(bound):ActivityRecipeEvidence.sources(exact,choice);
            separateSticks=job.activity()!=null && job.activity().production()!=null && job.activity().production().allowsSeparateSticks();
            destination=ResourceDelivery.destinationAddress(bound.request());
            site=choice==null?CraftingTablePlacement.target(bound.request()):null;
            digest=choice==null?fingerprint(RequestCodec.encode(bound.request())):choice.digest();
        }
    }
    private record Captured(List<FabricRecipeParticipants.Capture> inventories,FabricPlacementParticipant.Capture block) {
        List<NativeRecipeJournal.Participant> evidence() {
            var evidence=new ArrayList<>(FabricRecipeParticipants.evidence(inventories));
            if(block!=null)evidence.add(block.evidence());
            return List.copyOf(evidence);
        }
        void mark(Marker marker) {
            inventories.forEach(inventory->inventory.mark(marker));
            if(block!=null)block.mark(marker);
        }
    }
    private static final class Pending {
        final NativeRecipeJournal.Intent intent;
        final Jobs.Job owner;
        final List<ContainerRef> containers;
        final long actionDeadline;
        final CompletableFuture<NativeRecipeJournal.Entry> prepared;
        CompletableFuture<NativeRecipeJournal.Entry> result;
        int effects;
        Reason blocked;
        SplitWithdrawal split;
        Pending(NativeRecipeJournal.Intent intent,Jobs.Job owner,List<ContainerRef> containers,long actionDeadline,
                CompletableFuture<NativeRecipeJournal.Entry> prepared) {
            this.intent=intent; this.owner=owner; this.containers=containers; this.actionDeadline=actionDeadline; this.prepared=prepared;
        }
    }
    private record SplitWithdrawal(Captured original,Captured intermediate,ContainerRef remaining) { }

    FabricActivityRecipeEffects(FabricGatewayWorld world,JobLifecycleStore jobs,JobHistory history,ResourceLeaseService leases,
                                NativeRecipeJournal journal,AuthorityPolicy authority,Clock clock,Executor writer,
                                BiPredicate<Jobs.Job,ContainerRef> assistedWithdrawal,
                                java.util.function.Predicate<Jobs.Job> registeredStorageCurrent) {
        this.world=Objects.requireNonNull(world); this.jobs=Objects.requireNonNull(jobs); this.history=history;
        this.leases=Objects.requireNonNull(leases);
        this.journal=Objects.requireNonNull(journal); this.authority=Objects.requireNonNull(authority);
        this.clock=Objects.requireNonNull(clock); this.writer=Objects.requireNonNull(writer);
        this.assistedWithdrawal=Objects.requireNonNull(assistedWithdrawal);
        this.registeredStorageCurrent=Objects.requireNonNull(registeredStorageCurrent);
        participants=new FabricRecipeParticipants(world);
        blocks=new FabricPlacementParticipant(world.level());
    }

    Reason bind(Jobs.Job job,ValidatedRequest bound,ArtifactRef method,UUID id) {
        return bind(job, bound, method, id, false);
    }
    Reason bindContinuation(Jobs.Job job, ValidatedRequest bound, ArtifactRef method, UUID id) {
        return bind(job, bound, method, id, true);
    }
    private Reason bind(Jobs.Job job, ValidatedRequest bound, ArtifactRef method, UUID id, boolean continuing) {
        thread();
        if(journal.fenced() || !jobs.ready() || !leases.ready())return Reason.STORAGE_UNAVAILABLE;
        if(live.containsKey(id) || live.size()>=MAX_LIVE)return Reason.BUDGET_EXHAUSTED;
        try {
            var correlation=new RunCorrelation(id,method,null);
            var current=new JobLeaseOwners(jobs,clock).execution(bound,correlation);
            if(!LiveAttemptAuthority.unchanged(job,current) || !id.equals(job.current().id()))return Reason.STALE_OBSERVATION;
            if(!registeredStorageCurrent.test(job))return Reason.AUTHORITY_DENIED;
            var step=job.activity().current();
            if(!durable(step) || !step.artifact().equals(method) || !id.equals(step.attempt()))return Reason.REQUEST_INVALID;
            var exact=step.exactChoice()?ActivityRecipeEvidence.exactInvocation(job,bound,step.choice(),step.quantities()):null;
            var run=new Run(job,bound,exact,correlation,step.exactChoice()?step.choice().recipe():null);
            if(!claims(run))return Reason.STALE_OBSERVATION;
            if (continuing) {
                var rows = journal.entries(id);
                if (!continuable(job, job.current(), step, rows) || !job.current().resourceReceipts().equals(partial(job, job.current(), step, rows)))
                    return Reason.STALE_OBSERVATION;
                run.savedCraft = rows.getLast();
                run.savedPrefix = List.copyOf(rows);
                run.observedPhases = rows.size();
                run.observed = true;
            }
            live.put(id,run);
            return null;
        } catch(SecurityException denied){return Reason.AUTHORITY_DENIED;}
        catch(IllegalArgumentException | NullPointerException invalid){return Reason.REQUEST_INVALID;}
    }

    @Override public boolean owns(UUID run){thread(); return live.containsKey(run);}
    @Override public ContainerRef additionalInput(ValidatedRequest bound,RunCorrelation correlation) {
        thread();
        var run=bound(bound,correlation);
        if(run==null || run.choice==null || run.sources.containers().size()==1 || run.separateSticks)return null;
        var primary=((ContainerValue)bound.request().arguments().get("source")).value();
        return run.sources.containers().stream().filter(source->!source.equals(primary)).findFirst().orElseThrow();
    }

    @Override public Reason observePlacement(ValidatedRequest bound,RunCorrelation correlation,PlacementTransaction.Preflight captured) {
        thread();
        var run=bound(bound,correlation);
        if(run==null || run.site==null || run.observed || current(run)==null
                || !run.site.equals(captured.target()) || !run.sources.containers().getFirst().equals(captured.source()))
            return Reason.STALE_OBSERVATION;
        run.placement=captured;
        run.placementCustody=captured.custodyFingerprint();run.placementSource=captured.sourceFingerprint();
        run.observed=true;
        return null;
    }
    /** Direct and trial runs have an execution pin instead of a planned activity step.
     * Bind only after the original lease group and the native actor are both owned. */
    private Reason bindDirect(ValidatedRequest bound,RunCorrelation correlation) {
        if(journal.fenced() || !jobs.ready() || !leases.ready())return Reason.STORAGE_UNAVAILABLE;
        if(live.size()>=MAX_LIVE || live.containsKey(correlation.runId()))return Reason.BUDGET_EXHAUSTED;
        try {
            var job=new JobLeaseOwners(jobs,clock).execution(bound,correlation);
            if(job.activity()!=null || !job.current().open() || !job.current().resourceReceipts().isEmpty()
                    || !journal.entries(job.current().id()).isEmpty())return Reason.STALE_OBSERVATION;
            var exact=InstalledCraft.exact(bound);
            var sources=FabricProductionActivities.installedSources(bound.request());
            var choice=world.selectActivityChoice(exact,FabricProductionActivities.installedAuthority(world,authority,bound),sources);
            var run=new Run(job,bound,exact,correlation,choice);
            if(!claims(run) || current(run)==null)return Reason.STALE_OBSERVATION;
            live.put(correlation.runId(),run);
            return null;
        } catch(FabricConcreteRecipeChoices.Refused denied) { return denied.reason; }
        catch(SecurityException denied) {return Reason.AUTHORITY_DENIED;}
        catch(RuntimeException changed) {return Reason.STALE_OBSERVATION;}
    }

    @Override public Reason observe(ValidatedRequest bound,RunCorrelation correlation,Budgets.Ledger usage) {
        thread();
        if (InstalledCraft.ID.equals(bound.request().capability()) && !owns(correlation.runId())) {
            Reason denied=bindDirect(bound,correlation);
            if(denied!=null)return denied;
        }
        var run=bound(bound,correlation);
        if(run==null || run.site!=null || run.observed || current(run)==null)return Reason.STALE_OBSERVATION;
        usage.debit(Budgets.Kind.OBSERVATIONS,40L+27L*(run.sources.containers().size()+1));
        Reason denied=world.validateActivityChoice(run.exact,run.choice,permission(run),run.sources);
        if(denied==null)run.observed=true;
        return denied;
    }

    @Override public ExactRecipeResult poll(ValidatedRequest bound,RunCorrelation correlation,ActionHandle operation,
                                           Stage phase,Budgets.Ledger usage,long deadline) {
        thread();
        var run=bound(bound,correlation);
        if(run==null || !run.observed)return refusal(Reason.STALE_OBSERVATION,0);
        if(run.pending!=null)return advance(run,operation,phase,usage);
        var phases=run.site==null?PHASES:PLACEMENT;
        int batch=run.observedPhases/phases.size();
        if(batch>=(run.choice==null?1:run.choice.phaseBatchCount()) || phase!=phases.get(run.observedPhases%phases.size()))
            return refusal(Reason.REQUEST_INVALID,0);
        if(publicationPending())return waiting(0);
        var owner=current(run);
        if(owner==null)return refusal(Reason.INTERRUPTED,0);
        // A new physical write may follow only an acknowledged original Jobs receipt prefix.
        if(owner.current().resourceReceipts().size()!=run.observedPhases)return waiting(0);
        long stop=Math.min(Math.min(deadline,usage.deadline()),owner.current().allowance().deadlineEpochMillis());
        if(clock.millis()>stop)return refusal(Reason.BUDGET_EXHAUSTED,0);
        if(!permits(run,phase))return refusal(Reason.AUTHORITY_DENIED,0);
        // A settled approach can still be followed by ordinary gravity off a container edge.
        if(run.site==null && phase==Stage.WITHDRAW && world.awaitingRecipeLanding(run.actor,run.correlation.runId()))
            return waiting(0);
        try {
            List<ContainerRef> containers=containers(run,phase);
            usage.debit(Budgets.Kind.OBSERVATIONS,32L+54L*containers.size());
            if(run.site==null) {
                if(phase==Stage.WITHDRAW) {
                    var split=separateSources(run,batch);
                    run.context=split.isEmpty()?world.prepareChoice(run.exact,run.choice,batch,correlation.runId(),permission(run),run.sources):
                            world.prepareSeparatedChoice(run.exact,run.choice,batch,correlation.runId(),permission(run),run.sources,split.getFirst());
                }
                if (run.savedCraft != null && phase == Stage.DEPOSIT) {
                    var step = owner.activity().current();
                    if (!continuable(owner, owner.current(), step, journal.entries(run.attempt)))
                        return refusal(Reason.STALE_OBSERVATION,0);
                    var facility = run.choice.facility();
                    if (facility != null) {
                        var ref = facility.reference();
                        String currentIdentity = FabricFacilityIdentity.capture(world.level(), new BlockPos(ref.x(), ref.y(), ref.z()));
                        if (currentIdentity == null) return refusal(Reason.BUDGET_EXHAUSTED,0);
                        facility = new RecipeChoice.FacilityBinding(ref, currentIdentity);
                    }
                    run.context = world.continueRecipeDeposit(run.exact, run.choice, batch, correlation.runId(), permission(run), run.sources, facility);
                }
                if(run.context==null)return refusal(Reason.STALE_OBSERVATION,0);
            }
            var captured=capture(run,containers);
            if(run.observedPhases>0 && !journal.entries(run.attempt).getLast().result().after().getFirst()
                    .equals(captured.evidence().getFirst()))return refusal(Reason.STALE_OBSERVATION,0);
            NativeRecipeJournal.Participant deliveryTarget = null;
            if (phase == Stage.CRAFT && batch == run.choice.phaseBatchCount() - 1)
                deliveryTarget = participants.deliveryTarget(run.destination, true).evidence();
            var intent=new NativeRecipeJournal.Intent(id(operation.id(),"journal"),run.root,run.step,run.attempt,run.generation,
                    operation.id(),run.correlation.artifact().sha256(),run.digest,batch,phase,
                    owner.allowance().deadlineEpochMillis(),captured.evidence(),deliveryTarget);
            run.pending=new Pending(intent,owner,containers,stop,write(()->journal.prepare(intent)));
            return waiting(0);
        } catch(FabricConcreteRecipeChoices.Refused denied){return refusal(denied.reason,0);}
        catch(Budgets.Exhausted exhausted){return refusal(Reason.BUDGET_EXHAUSTED,0);}
        catch(RuntimeException unavailable){return refusal(Reason.TARGET_UNAVAILABLE,0);}
    }

    private static List<ContainerRef> separateSources(Run run,int batch) {
        if(!run.separateSticks || run.choice==null || run.sources.containers().size()!=2)return List.of();
        return ActivityRecipeEvidence.physicallySeparated(run.choice,batch)?run.sources.containers():List.of();
    }

    private Captured capture(Run run,List<ContainerRef> containers) {
        var block=run.site==null?null:blocks.capture(run.site,true);
        if(run.site!=null && block==null)throw new IllegalStateException("Native placement cell unavailable");
        return new Captured(participants.capture(run.actor,containers),block);
    }

    private ExactRecipeResult advance(Run run,ActionHandle operation,Stage phase,Budgets.Ledger usage) {
        Pending pending=run.pending;
        if(!pending.intent.operation().equals(operation.id()) || pending.intent.phase()!=phase)return refusal(Reason.STALE_OBSERVATION,pending.effects);
        if(!pending.prepared.isDone())return waiting(0);
        try { pending.prepared.join(); }
        catch(CompletionException failed){run.pending=null;return refusal(journal.fenced()?Reason.STORAGE_UNAVAILABLE:Reason.STORAGE_LIMIT_REACHED,0);}
        if(pending.result==null) {
            if(publicationPending())return waiting(pending.effects);
            if(pending.split==null)apply(run,pending,usage);
            else continueWithdrawal(run,pending,usage);
            return waiting(pending.effects);
        }
        if(!pending.result.isDone())return waiting(pending.effects);
        try {
            var entry=pending.result.join();
            if(entry.result().status()!=NativeRecipeJournal.Status.APPLIED) {
                if(pending.effects==0)run.pending=null;
                return refusal(pending.blocked==null?Reason.INTERRUPTED:pending.blocked,pending.effects);
            }
            var receipt=receipt(run.bound,run.choice,entry,pending.owner.activity()==null);
            if(pending.owner.activity()==null) {
                // A research trial is not driven by the activity dispatcher. Publish the same
                // Jobs prefix here, and wait for its asynchronous acknowledgement before proceeding.
                if(publicationPending())return waiting(pending.effects);
                var owner=current(run);
                if(owner==null)return refusal(Reason.INTERRUPTED,pending.effects);
                var rows=owner.current().resourceReceipts();
                if(rows.size()==run.observedPhases) {
                    var report=new Jobs.Report(run.attempt,run.generation,run.observedPhases+pending.effects,
                            usage.snapshot(),List.of(),null,List.of(receipt));
                    var change=jobs.recordExecutionResult(run.root,owner.guard(),report,owner.origin());
                    if(!change.accepted())return refusal(change.reason(),pending.effects);
                    return waiting(pending.effects);
                }
                if(rows.size()!=run.observedPhases+1 || !rows.getLast().equals(receipt))
                    return refusal(Reason.STALE_OBSERVATION,pending.effects);
            }
            appliedHere.add(entry.intent().token());
            if(run.savedCraft!=null)resumedPrefixes.put(run.attempt,run.savedPrefix);
            run.pending=null; run.observedPhases++;
            return new ExactRecipeResult(false,pending.effects,receipt,null);
        }catch(RuntimeException missing){return refusal(Reason.INTERRUPTED,pending.effects);}
    }

    private boolean publicationPending() {
        return jobs.unavailableReason()==Reason.BUDGET_EXHAUSTED || leases.failure()==null && !leases.ready();
    }

    private void apply(Run run,Pending pending,Budgets.Ledger usage) {
        var intent=pending.intent;
        var current=current(run);
        if(current==null || !LiveAttemptAuthority.unchanged(pending.owner,current) || clock.millis()>pending.actionDeadline
                || !permits(run,intent.phase())
                || intent.phase()==Stage.WITHDRAW && current.assistance()!=null
                    && !run.sources.containers().stream().allMatch(source -> assistedWithdrawal.test(current,source))) {
            noEffect(pending,current==null?Reason.INTERRUPTED:Reason.STALE_OBSERVATION,usage.snapshot());
            return;
        }
        Captured before;
        try {
            before=capture(run,pending.containers);
            if (intent.deliveryTarget() != null && !intent.deliveryTarget().equals(participants.deliveryTarget(run.destination, false).evidence())
                    || run.savedCraft != null && !continuable(current, current.current(), current.activity().current(),
                        journal.entries(run.attempt).subList(0, run.observedPhases))) {
                noEffect(pending, Reason.STALE_OBSERVATION, usage.snapshot());
                return;
            }
        }
        catch(RuntimeException unavailable){noEffect(pending,Reason.TARGET_UNAVAILABLE,usage.snapshot());return;}
        if(!intent.before().equals(before.evidence())) {noEffect(pending,Reason.STALE_OBSERVATION,usage.snapshot());return;}
        Budgets.Ledger.PhysicalEffect charge;
        try {charge=usage.beginPhysicalEffect();}
        catch(Budgets.Exhausted exhausted){noEffect(pending,Reason.BUDGET_EXHAUSTED,usage.snapshot());return;}
        String effect=fingerprint(intent.token().toString()), digest=intent.digest();
        var mutating=new Marker(effect,digest,MarkerPhase.MUTATING,"");
        NativeResult observed=null;
        try {
            before.mark(mutating);
            pending.effects=1;
            var split=intent.phase()==Stage.WITHDRAW?separateSources(run,intent.batch()):List.<ContainerRef>of();
            if(split.isEmpty())observed=run.site==null?performRecipe(run,pending,before):performPlacement(run,pending,before);
            else {
                var first=world.withdrawChoiceSource(run.context,split.getFirst(),false);
                var intermediate=capture(run,pending.containers);
                if(first.observation().kind()==ChoiceObservationKind.APPLIED) {
                    run.context=first.continuation();
                    pending.split=new SplitWithdrawal(before,intermediate,split.getLast());
                    return;
                }
                observed=first.observation().kind()==ChoiceObservationKind.PRECHECK_NO_EFFECT
                        && intent.before().equals(intermediate.evidence())
                        ?new NativeResult(NativeRecipeJournal.Status.NO_EFFECT,intermediate,first.observation().reason(),null)
                        :new NativeResult(NativeRecipeJournal.Status.UNCERTAIN,intermediate,Reason.INTERRUPTED,null);
            }
            pending.effects=observed.status()==NativeRecipeJournal.Status.NO_EFFECT?0:1;
            pending.blocked=observed.blocked();
        } catch(RuntimeException unavailable){pending.blocked=Reason.INTERRUPTED;}
        finally {charge.settle(pending.effects>0);}
        publishObservation(pending,observed,usage);
    }

    private void continueWithdrawal(Run run,Pending pending,Budgets.Ledger usage) {
        var split=pending.split;var source=split.remaining();
        var current=current(run);
        if(current==null || !LiveAttemptAuthority.retainsPendingOperation(pending.owner,current) || clock.millis()>pending.actionDeadline
                || !permits(run,Stage.WITHDRAW) || !permitsAt(run,Effect.MOVE,source.dimension(),source.x(),source.y(),source.z())) {
            publishObservation(pending,null,usage);
            return;
        }
        try {
            // Like the gateway, allow a stationary arrival poll at exact travel.
            // The ledger rejects any further measured block before a second withdrawal.
            if(!usage.canDebit(Budgets.Kind.OBSERVATIONS,1))throw new Budgets.Exhausted();
            var cell=new SurvivalGateway.Cell(source.dimension(),source.x(),source.y(),source.z());
            var movement=world.moveRecipe(run.actor,cell,1);
            usage.debit(Budgets.Kind.TRAVEL_BLOCKS,movement.travelBlocks());
            usage.debit(Budgets.Kind.OBSERVATIONS,movement.chargedWork());
            if(movement.impossible() || movement.chargedWork()>1 || movement.travelBlocks()>1) {
                publishObservation(pending,null,usage);
                return;
            }
            if(!movement.reached())return;
            var intermediate=capture(run,pending.containers);
            if(!split.intermediate().evidence().equals(intermediate.evidence())) {
                publishObservation(pending,null,usage);
                return;
            }
            var charge=usage.beginPhysicalEffect();
            boolean secondMayHaveWritten=true;
            NativeResult completed=null;
            try {
                var last=world.withdrawChoiceSource(run.context,source,true);
                var after=capture(run,pending.containers);
                secondMayHaveWritten=last.observation().kind()!=ChoiceObservationKind.PRECHECK_NO_EFFECT
                        || !after.evidence().equals(intermediate.evidence());
                if(last.observation().kind()==ChoiceObservationKind.APPLIED && FabricRecipeParticipants.applied(run.choice,
                        pending.intent.batch(),Stage.WITHDRAW,split.original().inventories(),after.inventories())) {
                    run.context=last.continuation();
                    completed=new NativeResult(NativeRecipeJournal.Status.APPLIED,after,null,null);
                }
            } finally {
                if(secondMayHaveWritten)pending.effects=2;
                charge.settle(secondMayHaveWritten);
            }
            publishObservation(pending,completed,usage);
        } catch(RuntimeException uncertain){publishObservation(pending,null,usage);}
    }

    private void publishObservation(Pending pending,NativeResult observed,Budgets.Ledger usage) {
        var intent=pending.intent;
        String digest=intent.digest();
        if(observed==null || observed.status()==NativeRecipeJournal.Status.UNCERTAIN) {
            pending.blocked=Reason.INTERRUPTED;
            submitResult(pending,new NativeRecipeJournal.Result(intent.token(),digest,NativeRecipeJournal.Status.UNCERTAIN,List.of(),usage.snapshot()));
            return;
        }
        var result=new NativeRecipeJournal.Result(intent.token(),digest,observed.status(),observed.after().evidence(),
                usage.snapshot(),observed.placement());
        var marker=new Marker(fingerprint(intent.token().toString()),digest,MarkerPhase.RESULT,result.digest());
        try {observed.after().mark(marker);}
        catch(RuntimeException invalid){pending.blocked=Reason.INTERRUPTED;submitResult(pending,new NativeRecipeJournal.Result(intent.token(),digest,NativeRecipeJournal.Status.UNCERTAIN,List.of(),usage.snapshot()));return;}
        submitResult(pending,result);
    }

    private record NativeResult(NativeRecipeJournal.Status status,Captured after,Reason blocked,NativeRecipeJournal.Placement placement) {}
    private NativeResult performRecipe(Run run,Pending pending,Captured before) {
        var intent=pending.intent;
        var nativeResult=world.executeChoice(run.context,ChoicePhase.valueOf(intent.phase().name()));
        var after=capture(run,pending.containers);
        if(nativeResult.observation().kind()==ChoiceObservationKind.PRECHECK_NO_EFFECT
                && intent.before().equals(after.evidence()))
            return new NativeResult(NativeRecipeJournal.Status.NO_EFFECT,after,nativeResult.observation().reason(),null);
        if(nativeResult.observation().kind()==ChoiceObservationKind.APPLIED
                && FabricRecipeParticipants.applied(run.choice,intent.batch(),intent.phase(),before.inventories(),after.inventories())) {
            run.context=nativeResult.continuation();
            return new NativeResult(NativeRecipeJournal.Status.APPLIED,after,null,null);
        }
        return new NativeResult(NativeRecipeJournal.Status.UNCERTAIN,after,Reason.INTERRUPTED,null);
    }

    private NativeResult performPlacement(Run run,Pending pending,Captured before) {
        boolean withdrawing=pending.intent.phase()==Stage.WITHDRAW;
        var actual=withdrawing?world.withdrawTableItem(run.actor,run.placement,run.placementCustody,run.placementSource):
                world.placeTable(run.actor,run.placement,run.placementCustody,run.placementSource);
        var after=capture(run,pending.containers);
        if(!actual.committed() && pending.intent.before().equals(after.evidence()))
            return new NativeResult(NativeRecipeJournal.Status.NO_EFFECT,after,
                    actual.reason()==null?Reason.TARGET_UNAVAILABLE:actual.reason(),null);
        var table=FabricConcreteRecipeChoices.itemKey(world.level(),new ItemStack(Items.CRAFTING_TABLE));
        boolean expected=withdrawing
                ? actual.withdrawn()==1 && actual.consumed()==0 && !actual.placed()
                        && before.block().block().isAir() && before.block().evidence().equals(after.block().evidence())
                : actual.withdrawn()==0 && actual.consumed()==1 && actual.placed() && after.block().placedFrom(before.block());
        if(actual.reason()!=null || !expected
                || !FabricRecipeParticipants.placement(table,pending.intent.phase(),before.inventories(),after.inventories(),run.placement.heldTable()))
            return new NativeResult(NativeRecipeJournal.Status.UNCERTAIN,after,Reason.INTERRUPTED,null);
        var evidence=new NativeRecipeJournal.Placement(run.placement.sourceIdentity(),run.placement.siteFingerprint(),
                actual.custodyBefore(),actual.custodyAfter(),withdrawing?"minecraft:air":"minecraft:crafting_table",actual.facilityIdentity());
        run.placementCustody=actual.custodyAfter();
        if(withdrawing)run.placementSource=actual.sourceAfter();
        return new NativeResult(NativeRecipeJournal.Status.APPLIED,after,null,evidence);
    }

    private void noEffect(Pending pending,Reason blocked,Map<Budgets.Kind,Long> usage) {
        pending.blocked=blocked;
        submitResult(pending,new NativeRecipeJournal.Result(pending.intent.token(),pending.intent.digest(),
                NativeRecipeJournal.Status.NO_EFFECT,pending.intent.before(),usage));
    }
    private void submitResult(Pending pending,NativeRecipeJournal.Result result){pending.result=write(()->journal.result(result));}

    private static boolean directEntry(Jobs.Job job,Jobs.Attempt attempt,NativeRecipeJournal.Entry entry) {
        var intent=entry.intent();
        return job.activity()==null && InstalledCraft.ID.equals(attempt.bound().request().capability())
                && intent.root().equals(job.id()) && intent.attempt().equals(attempt.id())
                && intent.generation()==attempt.generation() && intent.deadline()==job.allowance().deadlineEpochMillis()
                && intent.choice().equals(InstalledCraft.order(attempt.bound().request()).digest())
                && attempt.executions().stream().anyMatch(pin -> pin.runId().equals(intent.step())
                    && pin.artifact().capability().equals(InstalledCraft.ID) && pin.artifact().sha256().equals(intent.method()))
                && entry.result()!=null && entry.result().status()==NativeRecipeJournal.Status.APPLIED;
    }

    boolean acknowledged(Jobs.Job job,Jobs.Attempt attempt,ResourceDelivery.Receipt receipt) {
        thread();
        if(journal.fenced())return false;
        if(job.activity()==null)return journal.entries(attempt.id()).stream()
                .anyMatch(entry -> directEntry(job,attempt,entry)
                        && receipt.equals(receipt(attempt.bound(),null,entry,true)));
        var step=job.activity().forAttempt(attempt.id());
        if(!durable(step) || step.exactChoice()!=(receipt.choice()!=null))return false;
        var choice=step.exactChoice()?step.choice().recipe():null;
        for(var entry:journal.entries(attempt.id())) {
            var intent=entry.intent();
            if(matching(job,attempt,step,intent) && intent.operation().equals(receipt.operationId()) && entry.result()!=null
                    && entry.result().status()==NativeRecipeJournal.Status.APPLIED
                    && receipt.equals(receipt(attempt.bound(),choice,entry)))return true;
        }
        return false;
    }

    /** A preceding step is available only from this process's acknowledgements or saved native evidence. */
    boolean settled(Jobs.Job job,ActivityPayload.Step step) {
        thread();
        if(journal.fenced() || !durable(step) || step.attempt()==null)return false;
        var attempt=job.attempts().stream().filter(row->row.id().equals(step.attempt())).findFirst().orElse(null);
        if(attempt==null || attempt.open() || attempt.uncertain())return false;
        var rows=journal.entries(step.attempt());
        try {
            var receipts=complete(job,attempt,step,rows);
            return receipts!=null && receipts.equals(attempt.resourceReceipts())
                    && (rows.stream().allMatch(row->appliedHere.contains(row.intent().token()))
                        || resumedHere(step,rows) || restored(step,rows));
        }catch(RuntimeException unavailable){return false;}
    }

    private boolean resumedHere(ActivityPayload.Step step,List<NativeRecipeJournal.Entry> rows) {
        var prefix=resumedPrefixes.get(step.attempt());
        return prefix!=null && Integer.valueOf(prefix.size()).equals(step.savedPrefixEffects())
                && rows.size()==prefix.size()+1 && rows.subList(0,prefix.size()).equals(prefix)
                && appliedHere.contains(rows.getLast().intent().token());
    }

    Jobs.StoppedObservation observeStopped(Jobs.StoppedContext context,ActivityPayload.Choice choice) {
        thread();
        if(journal.fenced() || live.containsKey(context.attempt()))return Jobs.StoppedObservation.ambiguous("Native recipe writer unavailable or still live");
        try {
            var job=jobs.query(context.job(),context.origin());
            var step=job.activity()==null?null:job.activity().forAttempt(context.attempt());
            if(!durable(step) || !Objects.equals(step.choice(),choice) || !job.guard().equals(context.guard())
                    || !context.original().equals(job.current()))return Jobs.StoppedObservation.ambiguous("Original exact recipe attempt unavailable");
            var old=context.original();
            var rows=journal.entries(old.id());
            // Earlier integrated worlds may contain legacy placement attempts that never used this WAL.
            if(step.exactChoice() && rows.isEmpty() && old.effects()==0 && old.receiptCount()==0) {
                var result=new Execution(ExecutionStatus.INTERRUPTED,Reason.INTERRUPTED,0,null);
                return new Jobs.StoppedObservation(Jobs.StoppedKind.NO_EFFECT,
                        new Jobs.Report(old.id(),old.generation(),0,old.usage(),List.of(),result,List.of()),"Intact write-ahead journal has no native intent");
            }
            var receipts=complete(job,old,step,rows);
            boolean cancelledPartial=false;
            boolean continuing = receipts == null && job.cancellationOutcome() == null && continuable(job, old, step, rows);
            if (continuing) receipts = partial(job, old, step, rows);
            if(receipts==null && step.exactChoice() && job.cancellationOutcome()==Jobs.State.CANCELLED) {
                receipts=partial(job,old,step,rows);
                cancelledPartial=receipts!=null;
            }
            // A private acknowledgement plus exact current native participants may
            // settle cancellation in this process. It never certifies a save or
            // starts another execution. A new process must use restored provenance.
            boolean liveCancellation=cancelledPartial && rows.stream().allMatch(row->appliedHere.contains(row.intent().token()))
                    && participantAgreement(step,rows,false);
            if(receipts==null || !liveCancellation && !restored(step,rows))
                return Jobs.StoppedObservation.ambiguous("Required native participant saves are incomplete");
            long saved=ActivityRecipeEvidence.provedEffects(job,step,receipts);
            if(old.effects()>saved || old.resourceReceipts().size()>receipts.size()
                    || !old.resourceReceipts().equals(receipts.subList(0,old.resourceReceipts().size())))
                return Jobs.StoppedObservation.ambiguous("Stopped prefix differs from the authoritative attempt");
            var usage=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            usage.putAll(old.usage());
            for(var row:rows)row.result().usage().forEach((kind,used)->usage.merge(kind,used,Math::max));
            if(usage.getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L)!=saved
                    || usage.entrySet().stream().anyMatch(charge->charge.getValue()>old.allowance().maximum(charge.getKey())))
                return Jobs.StoppedObservation.ambiguous("Stopped effect accounting exceeds the original allowance");
            var result=continuing?null:cancelledPartial?new Execution(ExecutionStatus.CANCELLED,Reason.CANCELLED,saved,null):
                    new Execution(ExecutionStatus.SUCCEEDED,null,saved,
                    new EvidenceRef(rows.getLast().intent().token().toString(),"native-recipe:1",
                            context.origin().scope().domainId().toString()));
            return new Jobs.StoppedObservation(continuing?Jobs.StoppedKind.CONTINUABLE:cancelledPartial?Jobs.StoppedKind.PARTIAL:Jobs.StoppedKind.EFFECT_COMPLETE,
                    new Jobs.Report(old.id(),old.generation(),saved,usage,List.of(),result,receipts),
                    liveCancellation?"Original cancelled native prefix acknowledged here; exact current custody; no saved proof":
                            "Exact journal and native saved participants agree");
        }catch(RuntimeException unavailable){return Jobs.StoppedObservation.ambiguous("Exact recipe recovery evidence unavailable");}
    }

    private boolean continuable(Jobs.Job job, Jobs.Attempt attempt, ActivityPayload.Step step, List<NativeRecipeJournal.Entry> rows) {
        if (step == null || !step.exactChoice() || step.assignmentExpiresTick() == null || job.cancellationOutcome() != null
                || world.level().getGameTime() >= step.assignmentExpiresTick()
                || clock.millis() >= attempt.allowance().deadlineEpochMillis()) return false;
        var choice = step.choice().recipe();
        if (rows.size() != choice.phaseBatchCount() * PHASES.size() - 1 || partial(job, attempt, step, rows) == null) return false;
        try {
            var target = rows.getLast().intent().deliveryTarget();
            if (target == null || !restored(step, rows)) return false;
            var actual = participants.deliveryTarget(ResourceDelivery.destinationAddress(attempt.bound().request()), false);
            return actual.marker().restored() && target.equals(actual.evidence()) && savedFacility(job, choice.facility());
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    /** A new JVM may recognize the old facility token only through this root's saved native placement. */
    private boolean savedFacility(Jobs.Job job, RecipeChoice.FacilityBinding facility) {
        if (facility == null) return true;
        String address = FabricPlacementParticipant.address(facility.reference());
        for (var checkpoint : job.activity().checkpoints()) {
            var step = job.activity().forAttempt(checkpoint.attempt());
            if (step == null || !step.journaledProduction() || step.exactChoice()) continue;
            for (var row : journal.entries(checkpoint.attempt())) {
                if (row.intent().phase() != Stage.PLACE || row.result() == null || row.result().placement() == null
                        || !facility.identity().equals(row.result().placement().facilityIdentity()) || !accepted(row)) continue;
                for (var participant : row.result().after())
                    if (address.equals(participant.address()) && blocks.restored(facility.reference(), row, participant)) return true;
            }
        }
        return false;
    }

    private List<ResourceDelivery.Receipt> partial(Jobs.Job job,Jobs.Attempt attempt,ActivityPayload.Step step,
                                                  List<NativeRecipeJournal.Entry> rows) {
        var choice=step.choice().recipe();
        if(rows.isEmpty() || rows.size()>=choice.phaseBatchCount()*PHASES.size())return null;
        var receipts=new ArrayList<ResourceDelivery.Receipt>();
        for(var row:rows) {
            if(!matching(job,attempt,step,row.intent()) || row.result()==null
                    || row.result().status()!=NativeRecipeJournal.Status.APPLIED)return null;
            receipts.add(receipt(attempt.bound(),choice,row));
        }
        ActivityRecipeEvidence.quantity(job,attempt,step,receipts);
        return List.copyOf(receipts);
    }

    private List<ResourceDelivery.Receipt> complete(Jobs.Job job,Jobs.Attempt attempt,ActivityPayload.Step step,List<NativeRecipeJournal.Entry> rows) {
        var choice=step.exactChoice()?step.choice().recipe():null;
        if(rows.size()!=(choice==null?PLACEMENT.size():choice.phaseBatchCount()*PHASES.size()))return null;
        List<ResourceDelivery.Receipt> receipts=new ArrayList<>();
        for(var row:rows) {
            if(row.result()==null || row.result().status()!=NativeRecipeJournal.Status.APPLIED
                    || !matching(job,attempt,step,row.intent()) || choice==null && row.result().placement()==null)return null;
            receipts.add(receipt(attempt.bound(),choice,row));
        }
        return ActivityRecipeEvidence.completed(job,attempt,step,List.of(),receipts)?List.copyOf(receipts):null;
    }
    private static boolean matching(Jobs.Job job,Jobs.Attempt attempt,ActivityPayload.Step step,NativeRecipeJournal.Intent intent) {
        String digest=step.exactChoice()?step.choice().sha256():fingerprint(RequestCodec.encode(step.invocation()));
        return intent.root().equals(job.id()) && intent.step().equals(step.id()) && intent.attempt().equals(attempt.id())
                && intent.generation()==attempt.generation() && intent.choice().equals(digest)
                && intent.method().equals(step.artifact().sha256()) && intent.deadline()==job.allowance().deadlineEpochMillis();
    }
    private static boolean durable(ActivityPayload.Step step) {
        return step!=null && step.journaledProduction();
    }

    private record LastSaved(NativeRecipeJournal.Entry row,NativeRecipeJournal.Participant participant) {}
    private record LaterSaved(LastSaved saved, FacilityRef site) {}

    /** The saved recipe chain must start at the same acquired actor and recipient revisions. */
    boolean savedRecipeFollows(Jobs.Job job, dev.aivillages.core.kernel.runtime.evidence.NativeDeposit.Entry acquisition) {
        thread();
        if (journal.fenced() || live.values().stream().anyMatch(run -> run.root.equals(job.id()))) return false;
        try {
            var actor = FabricRecipeParticipants.actorAddress(job.responsible());
            var chest = FabricRecipeParticipants.chestAddress(acquisition.result().receipt().destination());
            Map<String, NativeRecipeJournal.Participant> previous = new HashMap<>();
            previous.put(actor, participants.acquisitionSnapshot(acquisition.result().actor(), actor));
            previous.put(chest, participants.acquisitionSnapshot(acquisition.result().chest(), chest));
            Map<String, LaterSaved> latest = new HashMap<>();
            for (var attempt : job.attempts()) {
                if (attempt.generation() <= acquisition.intent().key().generation()) continue;
                var step = job.activity().forAttempt(attempt.id());
                if (!durable(step)) return false;
                var rows = journal.entries(attempt.id());
                if (rows.isEmpty() && attempt.effects() != 0) return false;
                var site = step.exactChoice() ? null : CraftingTablePlacement.target(step.invocation());
                for (var row : rows) {
                    if (row.result() == null || row.result().status() != NativeRecipeJournal.Status.APPLIED || !accepted(row)) return false;
                    for (var before : row.intent().before()) {
                        var seen = previous.get(before.address());
                        if (seen != null && !seen.equals(before)) return false;
                    }
                    for (var after : row.result().after()) {
                        previous.put(after.address(), after);
                        latest.put(after.address(), new LaterSaved(new LastSaved(row, after), site));
                    }
                }
            }
            if (!latest.containsKey(actor) || !latest.containsKey(chest)) return false;
            return latest.values().stream().allMatch(witness -> {
                var saved = witness.saved();
                return witness.site() != null && saved.participant().address().equals(FabricPlacementParticipant.address(witness.site()))
                        ? blocks.restored(witness.site(), saved.row(), saved.participant())
                        : participants.restored(saved.row(), saved.participant());
            });
        } catch (RuntimeException unavailable) { return false; }
    }

    private boolean restored(ActivityPayload.Step step,List<NativeRecipeJournal.Entry> rows) {
        return participantAgreement(step,rows,true);
    }
    private boolean participantAgreement(ActivityPayload.Step step,List<NativeRecipeJournal.Entry> rows,boolean savedOnly) {
        Map<String,LastSaved> latest=new HashMap<>();
        for(var row:rows) {
            for(var before:row.intent().before()) {
                var prior=latest.get(before.address());
                if(prior!=null && !prior.participant().equals(before))return false;
            }
            for(var after:row.result().after())latest.put(after.address(),new LastSaved(row,after));
        }
        FacilityRef site=step.exactChoice()?null:CraftingTablePlacement.target(step.invocation());
        return !latest.isEmpty() && latest.values().stream().allMatch(witness->
                site!=null && witness.participant().address().equals(FabricPlacementParticipant.address(site))
                        ? blocks.restored(site,witness.row(),witness.participant())
                        : savedOnly?participants.restored(witness.row(),witness.participant()):
                                participants.liveCurrent(witness.row(),witness.participant()));
    }

    @Override public int possibleEffects(ActionHandle operation) {
        thread();
        var run=live.get(operation.runId());
        return run!=null && run.pending!=null && run.pending.intent.operation().equals(operation.id())?run.pending.effects:0;
    }
    @Override public void release(UUID id) {
        thread();
        var run=live.remove(id);
        if(run==null || run.pending==null || run.pending.result!=null || run.pending.effects>0)return;
        var pending=run.pending;
        pending.prepared.thenRun(()->noEffect(pending,Reason.INTERRUPTED,pending.owner.current().usage()));
    }

    boolean blocked(ValidatedRequest request,Effect effect,SurvivalGateway.Cell target) {
        thread();
        if(effect==Effect.MOVE || effect==Effect.OBSERVE)return false;
        if(journal.fenced())return true;
        var actor=((ActorValue)request.request().arguments().get("actor")).value();
        String actorAddress=FabricRecipeParticipants.actorAddress(actor);
        String targetAddress=FabricRecipeParticipants.chestAddress(new ContainerRef(target.dimension(),target.x(),target.y(),target.z()));
        String blockAddress=FabricPlacementParticipant.address(new FacilityRef(target.dimension(),target.x(),target.y(),target.z()));
        for(var entry:journal.entries()) {
            var intent=entry.intent();
            var run=live.get(intent.attempt());
            if(run==null)run=live.get(intent.step());
            if(run!=null && run.attempt.equals(intent.attempt()) && run.bound.equals(request)
                    && world.holds(actor,run.correlation.runId()))continue;
            if(entry.result()!=null && entry.result().status()==NativeRecipeJournal.Status.NO_EFFECT)continue;
            if(intent.before().stream().noneMatch(p->p.address().equals(actorAddress) || p.address().equals(targetAddress)
                    || p.address().equals(blockAddress)))continue;
            if(entry.result()!=null && entry.result().status()==NativeRecipeJournal.Status.APPLIED && accepted(entry))continue;
            return true;
        }
        return false;
    }

    private boolean accepted(NativeRecipeJournal.Entry entry) {
        var intent=entry.intent();
        try {
            Jobs.Job job = null;
            for (var row : jobs.snapshot().jobs()) {
                if (row.id().equals(intent.root())) {
                    job = row;
                    break;
                }
            }
            // An acknowledged Job archive is a read model, never a new owner or
            // proof from current inventory counts. Missing/unknown history fences.
            if(job==null && history!=null && history.ready())job=history.archived(intent.root());
            if(job==null)return false;
            if (dev.aivillages.core.kernel.LogisticsRuntimeAdapter.savedSettlement(job, job.current()))
                return dev.aivillages.core.kernel.LogisticsRuntimeAdapter.originalEffect(job, entry);
            if(job.activity()==null) {
                var attempt=job.current();
                return attempt!=null && directEntry(job,attempt,entry)
                        && attempt.resourceReceipts().contains(receipt(attempt.bound(),null,entry,true));
            }
            var previous = acceptedReceipts.get(intent.token());
            if (previous != null && previous.owner() == job && previous.evidence() == entry) return true;
            var attempt=job.attempts().stream().filter(row->row.id().equals(intent.attempt())).findFirst().orElse(null);
            var step=attempt==null?null:job.activity().forAttempt(attempt.id());
            if(!durable(step) || !matching(job,attempt,step,intent))return false;
            var expected=receipt(attempt.bound(),step.exactChoice()?step.choice().recipe():null,entry);
            if (!attempt.resourceReceipts().contains(expected)) return false;
            acceptedReceipts.put(intent.token(), new AcceptedReceipt(job, entry));
            return true;
        }catch(RuntimeException unavailable){return false;}
    }

    private Jobs.Job current(Run run) {
        try {
            if(journal.fenced() || !jobs.ready() || !leases.ready() || !claims(run))return null;
            var job=new JobLeaseOwners(jobs,clock).execution(run.bound,run.correlation);
            if(!job.id().equals(run.root) || job.generation()!=run.generation || job.state()!=Jobs.State.ACTIVE
                    || job.current()==null || !job.current().open() || job.current().uncertain()
                    || (job.activity()==null ? !InstalledCraft.ID.equals(run.bound.request().capability())
                        || !run.correlation.runId().equals(run.step)
                        : job.activity().current()==null || !job.activity().current().id().equals(run.step))
                    || !job.current().id().equals(run.attempt) || jobs.stopPending(job.id(),job.generation(),job.origin())
                    || clock.millis()>job.current().allowance().deadlineEpochMillis()
                    || !world.holds(run.actor,run.correlation.runId()) || !registeredStorageCurrent.test(job))return null;
            return job;
        }catch(SecurityException revoked){return null;}
    }
    private boolean claims(Run run) {
        var owner=new ResourceLeases.Owner(run.root,run.generation);
        UUID worldId=run.bound.context().scope().worldId();
        var resources=new LinkedHashSet<ResourceLeases.Resource>();
        for(var source:run.sources.containers())resources.add(ResourceLeases.Resource.recipeSource(worldId,source));
        if(run.site!=null)resources.add(ResourceLeases.Resource.space(worldId,CraftingTablePlacement.workspace(run.bound.request())));
        else {
            if(!run.sources.containers().contains(run.destination))resources.add(ResourceLeases.Resource.facility(worldId,run.destination));
            if(run.choice.facility()!=null)resources.add(ResourceLeases.Resource.table(worldId,run.choice.facility().reference()));
        }
        UUID group=null;
        var snapshot=leases.snapshot();
        for(var lease:snapshot.leases()) {
            if(!lease.owner().equals(owner) || !lease.origin().equals(run.bound.context())
                    || !lease.epoch().equals(snapshot.epoch()) || lease.state()!=ResourceLeases.State.ACTIVE
                    || lease.expires()<=world.tick() || !resources.remove(lease.resource()))continue;
            if(group==null)group=lease.group();else if(!group.equals(lease.group()))return false;
        }
        return resources.isEmpty();
    }
    private ChoiceAuthority permission(Run run) {
        return new ChoiceAuthority() {
            public boolean permits(TrustedContext caller,ActorRef actor,ContainerRef target,ChoicePhase phase) {
                if(!caller.equals(run.bound.context()) || !actor.equals(run.actor))return false;
                boolean source=run.sources.containers().contains(target), destination=target.equals(run.destination);
                if(!source && !destination)return false;
                Effect effect=phase==ChoicePhase.WITHDRAW && source?Effect.WITHDRAW:
                        phase==ChoicePhase.DEPOSIT && destination?Effect.TRANSFER:Effect.OBSERVE;
                return permitsAt(run,effect,target.dimension(),target.x(),target.y(),target.z());
            }
            public boolean permitsFacility(TrustedContext caller,ActorRef actor,FacilityRef target,ChoicePhase phase) {
                return caller.equals(run.bound.context()) && actor.equals(run.actor) && run.choice.facility()!=null
                        && run.choice.facility().reference().equals(target)
                        && permitsAt(run,phase==ChoicePhase.CRAFT?Effect.CRAFT:Effect.OBSERVE,target.dimension(),target.x(),target.y(),target.z());
            }
            public boolean permitsHeldSticks(TrustedContext caller,ActorRef actor,ChoicePhase phase) {
                if(!run.bound.context().equals(caller) || !actor.equals(run.actor) || !actor.equals(run.sources.heldSticks()))return false;
                var nativeActor=world.recipeActor(actor);
                if(nativeActor==null || !world.holds(actor,run.attempt))return false;
                var pos=nativeActor.blockPosition();
                return permitsAt(run,phase==ChoicePhase.CRAFT?Effect.CRAFT:Effect.OBSERVE,
                        actor.dimension(),pos.getX(),pos.getY(),pos.getZ());
            }
        };
    }
    private boolean permits(Run run,Stage phase) {
        if(run.site!=null) {
            var source=run.sources.containers().getFirst();
            return permitsAt(run,phase==Stage.WITHDRAW?Effect.WITHDRAW:Effect.OBSERVE,source.dimension(),source.x(),source.y(),source.z())
                    && permitsAt(run,phase==Stage.PLACE?Effect.PLACE:Effect.OBSERVE,run.site.dimension(),run.site.x(),run.site.y(),run.site.z());
        }
        var permission=permission(run);
        ChoicePhase nativePhase=ChoicePhase.valueOf(phase.name());
        if(run.sources.heldSticks()!=null && !permission.permitsHeldSticks(run.bound.context(),run.actor,nativePhase))return false;
        if(!permission.permits(run.bound.context(),run.actor,run.destination,nativePhase))return false;
        for(var box:run.sources.containers())if(!permission.permits(run.bound.context(),run.actor,box,nativePhase))return false;
        return run.choice.facility()==null || permission.permitsFacility(run.bound.context(),run.actor,run.choice.facility().reference(),nativePhase);
    }
    private boolean permitsAt(Run run,Effect effect,String dimension,int x,int y,int z) {
        return authority.currentlyAllows(run.bound,run.correlation.runId(),effect,new EffectTarget(dimension,x,y,z))
                && world.permit(run.bound,effect,new SurvivalGateway.Cell(dimension,x,y,z))==null;
    }
    private static List<ContainerRef> containers(Run run,Stage phase) {
        return switch(phase) {case WITHDRAW->run.sources.containers();case DEPOSIT->List.of(run.destination);default->List.of();};
    }
    private Run bound(ValidatedRequest bound,RunCorrelation correlation) {
        var run=live.get(correlation.runId());
        return run==null || !run.bound.equals(bound) || !run.correlation.equals(correlation)?null:run;
    }
    private static ResourceDelivery.Receipt receipt(ValidatedRequest bound,RecipeChoice choice,NativeRecipeJournal.Entry entry) {
        return receipt(bound,choice,entry,false);
    }
    private static ResourceDelivery.Receipt receipt(ValidatedRequest bound,RecipeChoice choice,NativeRecipeJournal.Entry entry,boolean direct) {
        var intent=entry.intent();
        if(choice==null && !direct)return placementReceipt(bound,entry);
        long quantity=direct ? InstalledCraft.units(bound.request(),intent.batch(),intent.phase()) : switch(intent.phase()) {
            case WITHDRAW->choice.phaseBatches(intent.batch()).stream().mapToLong(plan->plan.withdrawals().size()).sum();
            case CRAFT->choice.phaseProduction(intent.batch());
            case DEPOSIT->choice.phaseDelivery(intent.batch());
            default->throw new IllegalStateException("Exact recipe receipt phase");
        };
        var witness=new ResourceDelivery.ChoiceWitness(intent.root(),intent.step(),intent.attempt(),intent.generation(),intent.choice(),
                intent.batch(),intent.token(),intent.before().getFirst().slots(),entry.result().after().getFirst().slots());
        return ActivityRecipeEvidence.receipt(bound,id(intent.operation(),"receipt"),direct ? intent.step() : intent.attempt(),intent.operation(),
                id(intent.attempt(),"batch-"+intent.batch()),intent.phase(),quantity,witness);
    }
    private static ResourceDelivery.Receipt placementReceipt(ValidatedRequest bound,NativeRecipeJournal.Entry entry) {
        var intent=entry.intent();var actual=Objects.requireNonNull(entry.result().placement());
        var actor=((ActorValue)bound.request().arguments().get("actor")).value();
        var source=((ContainerValue)bound.request().arguments().get("source")).value();
        var evidence=new PlacementTransaction.Evidence(CraftingTablePlacement.target(bound.request()),actual.sourceIdentity(),actual.siteFingerprint(),
                actual.custodyBefore(),actual.custodyAfter(),actual.blockState(),actual.facilityIdentity());
        return new ResourceDelivery.Receipt(id(intent.operation(),"receipt"),bound.context(),intent.attempt(),intent.operation(),
                id(intent.attempt(),"batch-0"),actor,ResourceLeases.point(source),CraftingTablePlacement.address(bound.request()),
                ResourceDelivery.CRAFTING_TABLE,intent.phase(),1,new ResourceDelivery.BlockPosition(source.dimension(),source.x(),source.y(),source.z()),
                List.of(),null,evidence);
    }
    private static UUID id(UUID parent,String label){return UUID.nameUUIDFromBytes((parent+":"+label).getBytes(StandardCharsets.UTF_8));}
    private static ExactRecipeResult waiting(int effects){return new ExactRecipeResult(true,effects,null,null);}
    private static ExactRecipeResult refusal(Reason reason,int effects){return new ExactRecipeResult(false,effects,null,reason);}
    @FunctionalInterface private interface Write { NativeRecipeJournal.Entry call() throws IOException; }
    private CompletableFuture<NativeRecipeJournal.Entry> write(Write action) {
        return CompletableFuture.supplyAsync(()->{try{return action.call();}catch(IOException error){throw new CompletionException(error);}},writer);
    }
    private void thread(){if(!world.onGameThread())throw new IllegalStateException("Exact recipe server thread");}
}
