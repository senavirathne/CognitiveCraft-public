package dev.aivillages.core.kernel.runtime.activity;

import dev.aivillages.core.kernel.*;
import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Jobs.*;

/** Callable A boundary. Deterministic proposals are data; Jobs owns every publication and result. */
public final class ActivityRuntime {
    public record Proposal(int version,UUID id,UUID root,Guard expected,String token,CapabilityRequest request,
                           ArtifactRef artifact,ActivityPayload.Choice choice,ActivityPayload.Quantities quantities,
                           Budgets.Limits allowance,int plannedSteps,boolean integrated,long goalCredit) {
        public Proposal(int version,UUID id,UUID root,Guard expected,String token,CapabilityRequest request,
                        ArtifactRef artifact,ActivityPayload.Choice choice,ActivityPayload.Quantities quantities,
                        Budgets.Limits allowance,int plannedSteps) {
            this(version,id,root,expected,token,request,artifact,choice,quantities,allowance,plannedSteps,false,quantities.demand());
        }
        public Proposal {
            Objects.requireNonNull(id);Objects.requireNonNull(root);Objects.requireNonNull(expected);Objects.requireNonNull(request);
            Objects.requireNonNull(artifact);Objects.requireNonNull(quantities);Objects.requireNonNull(allowance);
            if(version!=1 || token==null || !token.matches("[A-Za-z0-9._:-]{1,64}") || plannedSteps<1 || plannedSteps>8
                    || goalCredit!=0 && goalCredit!=quantities.demand() || !integrated && goalCredit!=quantities.demand()
                    || choice!=null && choice.exactRecipe()&&!integrated)
                throw new IllegalArgumentException("Proposal envelope");
        }
        public String signature(){return ActivityPayload.digest(RequestCodec.encode(request)+"\n"+artifact+"\n"+choice+"\n"+quantities
                +(integrated?"\nexact-activity\n"+goalCredit:""));}
        public String bodyDigest(){var maxima=new TreeMap<String,Long>();allowance.maxima().forEach((k,v)->maxima.put(k.name(),v));
            return ActivityPayload.digest(signature()+"\n"+StrictJson.canonical(Map.of("maxima",maxima,"deadline",allowance.deadlineEpochMillis(),"plannedSteps",(long)plannedSteps)));}
    }
    public enum Validation { UNAVAILABLE, INVALID, VALID }
    /** Joint adapter obligation: exact recipe semantics AND original prepared-effect observations.
     * A09 deliberately supplies no implementation capable of generalized recipe execution/recovery. */
    public interface SemanticAdapter {
        Validation validate(ActivityPayload.Choice choice,ActivityPayload.Quantities quantities,CapabilityRequest exactBindings);
        default Validation validate(Job root,ValidatedRequest invocation,ActivityPayload.Choice choice,
                                    ActivityPayload.Quantities quantities) {return Validation.UNAVAILABLE;}
        default boolean acknowledged(Job root,Attempt attempt,ResourceDelivery.Receipt receipt){return false;}
        StoppedObservation observeStopped(StoppedContext original,ActivityPayload.Choice choice);
        static SemanticAdapter unavailable(){return new SemanticAdapter(){
            public Validation validate(ActivityPayload.Choice c,ActivityPayload.Quantities q,CapabilityRequest r){return Validation.UNAVAILABLE;}
            public StoppedObservation observeStopped(StoppedContext c,ActivityPayload.Choice choice){return StoppedObservation.ambiguous("Exact-choice host adapter unavailable");}
        };}
    }
    public record Availability(boolean known,long observedTick,long destinationQuantity,long actorQuantity,String blocker,boolean previousEffectsSettled) {
        public Availability(boolean known,long observedTick,long destinationQuantity,long actorQuantity,String blocker){this(known,observedTick,destinationQuantity,actorQuantity,blocker,true);}
        public Availability {
            if(observedTick<0 || destinationQuantity<0 || destinationQuantity>8192 || actorQuantity<0 || actorQuantity>512
                    || blocker==null || blocker.length()>128 || !known && (destinationQuantity!=0 || actorQuantity!=0))
                throw new IllegalArgumentException("Bounded scoped availability");
        }
        public static Availability unavailable(){return new Availability(false,0,0,0,"current availability unavailable",false);}
    }
    @FunctionalInterface public interface ObservationSource { Availability observe(Job authorized); }
    public enum Next { PREPARE, WAITING_FOR_PLAYER, PREPARED_FOR_DISPATCH, EXECUTING, RECOVER_OR_SETTLE, INTEGRATION_PENDING, CANCEL_OR_SETTLE, TERMINAL, EXPIRED, WAIT_NATIVE_SETTLEMENT, LEGACY }
    public record AppliedEffect(UUID step,UUID attempt,long generation,UUID run,UUID operation,UUID batch,UUID receipt,String stage,long quantity){}
    public record Snapshot(int schema,UUID world,UUID root,long revision,ActivityPayload.GoalMode goalMode,
                           CapabilityRequest goal,long confirmedCredit,long remainingGoal,ActorRef actor,long generation,UUID attempt,
                           State state,boolean cancellationIntent,List<ActivityPayload.Checkpoint> checkpoints,int verifiedCheckpoints,
                           Integer plannedSteps,ActivityPayload.Evidence lastPhysicalEvidence,UUID currentStep,Next next,String blocker,
                           Budgets.Limits remaining,Map<Budgets.Kind,Long> cumulativeUsage,long originalDeadline,
                           Availability availability,List<AppliedEffect> acceptedEffects,List<CapabilityId> supportedPrimitives,int repeatedSignatures,boolean plannerEnabled) {
        public Snapshot {checkpoints=List.copyOf(checkpoints);cumulativeUsage=Map.copyOf(cumulativeUsage);supportedPrimitives=List.copyOf(supportedPrimitives);acceptedEffects=List.copyOf(acceptedEffects);if(acceptedEffects.size()>64)throw new IllegalArgumentException("Bounded effect projection");}
    }
    private final JobLifecycleStore jobs;
    private final ObservationSource observation;
    private final List<CapabilityId> supported;
    public ActivityRuntime(JobLifecycleStore jobs,ObservationSource observation) {this(jobs,observation,List.of(OakLogDelivery.ID,BirchLogDelivery.ID,CropDelivery.ID));}
    public ActivityRuntime(JobLifecycleStore jobs,ObservationSource observation,List<CapabilityId> supported) {
        this.jobs=Objects.requireNonNull(jobs);this.observation=Objects.requireNonNull(observation);this.supported=List.copyOf(supported);
        if(this.supported.size()>8 || new HashSet<>(this.supported).size()!=this.supported.size())throw new IllegalArgumentException("Finite supported runtime catalogue");
    }
    public Change create(UUID root,CapabilityRequest goal,TrustedContext caller,ObservationRef observed,Budgets.Limits limits,int plannedSteps) {
        return jobs.createActivity(root,goal,caller,observed,limits,plannedSteps);
    }
    public Change prepare(Proposal proposal,TrustedContext caller){return jobs.prepareActivity(proposal,caller);}
    public Change cancel(UUID root,Guard expected,TrustedContext caller){return jobs.cancel(root,expected,caller);}
    public Snapshot snapshot(UUID root,TrustedContext caller) {
        Job job=jobs.query(root,caller);if(job.parent()!=null)throw new IllegalArgumentException("Activity root required");
        var p=job.activity();var a=job.current();boolean uncertain=a!=null&&a.open()&&job.state()!=State.ACTIVE;
        boolean cancelling=job.cancellationOutcome()!=null||job.state()==State.CANCELLING;
        long goal=((IntValue)job.request().request().arguments().get("amount")).value();
        long credit=job.fulfilled();var checkpoints=p==null?List.<ActivityPayload.Checkpoint>of():p.checkpoints();
        boolean stoppedPreparation=!job.state().terminal() && p!=null && p.current()!=null && a!=null && !a.open()
                && a.id().equals(p.current().attempt());
        Availability available;
        try{available=Objects.requireNonNull(observation.observe(job));}catch(RuntimeException unavailable){available=Availability.unavailable();}
        Next next=p==null?Next.LEGACY:!job.state().terminal()&&cancelling?Next.CANCEL_OR_SETTLE:
                !job.state().terminal()&&(uncertain || stoppedPreparation)?Next.RECOVER_OR_SETTLE:
                job.state()==State.ACTIVE?Next.EXECUTING:!checkpoints.isEmpty()&&!available.previousEffectsSettled()?Next.WAIT_NATIVE_SETTLEMENT:
                job.state().terminal()?Next.TERMINAL:jobs.deadlineExpired(root,caller)?Next.EXPIRED:
                job.waitingForAssistance()?Next.WAITING_FOR_PLAYER:p.blocker()==ActivityPayload.Blocker.INTEGRATION_PENDING?Next.INTEGRATION_PENDING:
                !supported.contains(job.request().request().capability()) && (p.production()==null || !jobs.productionPlanningReady())?
                    Next.INTEGRATION_PENDING:p.current()!=null?Next.PREPARED_FOR_DISPATCH:Next.PREPARE;
        String blocker=next==Next.WAITING_FOR_PLAYER?"awaiting authorized player assistance":next==Next.WAIT_NATIVE_SETTLEMENT?"original checkpoint native settlement pending":next==Next.EXPIRED?"original absolute deadline expired":uncertain?"uncertain original effect; no replay":stoppedPreparation?
                "original prepared segment stopped; no retry authority":p!=null&&p.blocker()==ActivityPayload.Blocker.INTEGRATION_PENDING?
                "exact-choice semantic/host adapter unavailable":p!=null && p.production()!=null && !p.production().blocker().isBlank()?
                p.production().blocker():job.reason()==null?"":job.reason().name();
        Budgets.Limits limits;
        try{limits=jobs.remainingAllowance(root,caller);}
        catch(SecurityException readOnlyHistory) {
            var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            for(var k:Budgets.Kind.values())maxima.put(k,job.state().terminal()&&job.attempts().stream().noneMatch(Attempt::open)?Math.max(0,job.allowance().maximum(k)-job.usage().getOrDefault(k,0L)):0L);
            limits=new Budgets.Limits(maxima,job.allowance().deadlineEpochMillis());
        }
        int repeated=p==null?0:p.steps().size()-(int)p.steps().stream().map(ActivityPayload.Step::signature).distinct().count();
        var effects=new ArrayList<AppliedEffect>();
        for(var c:checkpoints) {
            var original=job.attempts().stream().filter(v->v.id().equals(c.attempt())).findFirst().orElseThrow();
            for(var r:original.resourceReceipts())effects.add(new AppliedEffect(c.step(),original.id(),original.generation(),r.runId(),r.operationId(),r.batchId(),r.receiptId(),r.stage().name(),r.quantity()));
            for(var r:original.receipts())effects.add(new AppliedEffect(c.step(),original.id(),original.generation(),r.runId(),null,r.batchId(),r.receiptId(),r.stage().name(),r.wheat()));
        }
        return new Snapshot(1,jobs.snapshot().worldId(),root,job.revision(),p==null?null:p.mode(),job.request().request(),credit,
                Math.max(0,goal-credit),a==null?job.responsible():a.worker(),job.generation(),a==null?null:a.id(),job.state(),cancelling,
                checkpoints,checkpoints.size(),p==null?null:p.plannedSteps(),checkpoints.isEmpty()?null:checkpoints.getLast().evidence(),
                p==null?null:p.currentStep(),next,blocker,limits,job.usage(),job.allowance().deadlineEpochMillis(),available,effects,
                supported,repeated,p!=null && p.production()!=null && jobs.productionPlanningReady());
    }
}
