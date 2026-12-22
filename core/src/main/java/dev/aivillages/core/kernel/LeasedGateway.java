package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.runtime.activity.ActivityRecipeEvidence;
import java.util.*;
import java.util.function.LongSupplier;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.ResourceLeases.*;
import static dev.aivillages.core.kernel.Outcomes.Reason;

/** Bounded coordination decorator; the existing gateway remains the only physical effect owner. */
public final class LeasedGateway implements Procedure.Gateway {
    public record Binding(Owner owner, List<Demand> demands, Long assignmentExpiresTick) {
        public Binding(Owner owner, List<Demand> demands) { this(owner, demands, null); }
        public Binding { Objects.requireNonNull(owner);demands=List.copyOf(demands);
            if(demands.isEmpty() || demands.size()>4 || assignmentExpiresTick!=null && assignmentExpiresTick<1)
                throw new IllegalArgumentException("Lease binding"); }
    }
    @FunctionalInterface public interface Bindings { Binding bind(ValidatedRequest request,RunCorrelation run); }
    @FunctionalInterface public interface Admission { Result prepare(ValidatedRequest request,RunCorrelation run); }
    private static final class Run {
        final ValidatedRequest request;
        final RunCorrelation correlation;
        final Binding binding;
        Result acquisition;
        boolean released;
        Run(ValidatedRequest request,RunCorrelation correlation,Binding binding) {
            this.request=request;this.correlation=correlation;this.binding=binding;
        }
    }
    private static final class Action {
        final ActionHandle handle;
        final Run run;
        final PrimitiveRequirement primitive;
        final Map<String,Value> arguments;
        final Budgets.Ledger usage;
        final long started;
        long polled=-1,accounted;
        ActionHandle nativeHandle;
        Procedure.Handoff handoff;
        ActionReceipt current,saved;
        Ref consuming;
        CropDelivery.CropReceipt consumption;
        UUID oakConsumption;
        ResourceDelivery.Receipt ingredientConsumption;
        final java.util.ArrayDeque<Map.Entry<Ref,ResourceDelivery.Receipt>> ingredients=new java.util.ArrayDeque<>();
        Action(ActionHandle handle,Run run,PrimitiveRequirement primitive,Map<String,Value> arguments,
               Budgets.Ledger usage,long tick) {
            this.handle=handle;this.run=run;this.primitive=primitive;this.arguments=Map.copyOf(arguments);
            this.usage=usage;started=tick;accounted=tick;current=new ActionReceipt(handle,false,0,List.of(),null);
        }
    }
    private final Thread thread=Thread.currentThread();
    private final SurvivalGateway delegate;
    private final ResourceLeaseService leases;
    private final Bindings bindings;
    private final LongSupplier ticks;
    private final long duration,waitingTicks;
    private final int maxRuns,maxHandles;
    private Admission admission = (request,run) -> new Result(Code.VALID,null,null,List.of(),0,0);
    private final Map<UUID,Run> runs=new LinkedHashMap<>();
    private final Map<UUID,Action> actions=new LinkedHashMap<>();
    public LeasedGateway(SurvivalGateway delegate,ResourceLeaseService leases,Bindings bindings,
                         LongSupplier ticks,long duration,long waitingTicks,int maxRuns,int maxHandles) {
        this.delegate=Objects.requireNonNull(delegate);this.leases=Objects.requireNonNull(leases);
        this.bindings=Objects.requireNonNull(bindings);this.ticks=Objects.requireNonNull(ticks);
        if(duration<1 || duration>leases.settings().duration() || waitingTicks<1 || waitingTicks>1200
                || maxRuns<1 || maxRuns>64 || maxHandles<1 || maxHandles>512)
            throw new IllegalArgumentException("Bounded lease gateway");
        this.duration=duration;this.waitingTicks=waitingTicks;this.maxRuns=maxRuns;this.maxHandles=maxHandles;
    }
    public static Binding workspaces(JobLeaseOwners owners,ValidatedRequest request,RunCorrelation run) {
        if(CraftingTablePlacement.is(request.request().capability())) {
            var job=owners.execution(request,run);
            return new Binding(new Owner(job.id(),job.generation()),placementDemands(request,durablePlacement(job,request)));
        }
        if(RecipeProduction.executable(request.request().capability()))return recipeWorkspaces(owners,request,run);
        return acquisitionWorkspaces(owners.byRun(request,run),request,null);
    }
    private static Binding acquisitionWorkspaces(Owner owner, ValidatedRequest request, Long assignmentExpiresTick) {
        UUID world=request.context().scope().worldId();
        Cuboid source=ResourceDelivery.sourceArea(request.request());
        ContainerRef destination=((ContainerValue)request.request().arguments().get("destination")).value();
        return new Binding(owner,List.of(new Demand(Resource.space(world,source),1),
                new Demand(Resource.facility(world,destination),1)),assignmentExpiresTick);
    }
    /** Trusted authority preparation; existing coordination remains the sole lease owner. */
    public void admission(Admission admission) { checkThread();this.admission=Objects.requireNonNull(admission); }
    public static Admission mandates(MandateRegistry mandates,AuthorityPolicy direct) {
        Objects.requireNonNull(mandates);Objects.requireNonNull(direct);
        return (request,run) -> {
            ActorRef actor=((ActorValue)request.request().arguments().get("actor")).value();
            if(!mandates.reservedRun(run.runId()) && direct.currentlyAllows(actor,Effect.OBSERVE,request.context()))
                return new Result(Code.VALID,null,null,List.of(),0,0);
            var change=mandates.prepare(request,run);
            return new Result(change.status()==Mandates.Status.PENDING?Code.PENDING:change.accepted()?Code.VALID:Code.REJECTED,
                    change.reason(),null,List.of(),0,0);
        };
    }
    public static Binding cropWorkspaces(JobLeaseOwners owners,ValidatedRequest request,RunCorrelation run) {
        if(CraftingTablePlacement.is(request.request().capability()))return workspaces(owners,request,run);
        if(RecipeProduction.executable(request.request().capability()))return recipeWorkspaces(owners,request,run);
        Binding spaces;
        if (LogAcquisition.is(request.request().capability())) {
            var job = owners.execution(request, run);
            var step = job.activity() == null ? null : job.activity().current();
            if (step != null && step.integrated() && step.savedPrefixEffects() != null)
                return acquisitionWorkspaces(new Owner(job.id(),job.generation()),request,step.assignmentExpiresTick());
            spaces = acquisitionWorkspaces(new Owner(job.id(),job.generation()),request,null);
        } else spaces = workspaces(owners,request,run);
        var demands=new ArrayList<>(spaces.demands());
        demands.add(new Demand(sourceResource(request.context().scope().worldId(),request),
                ((IntValue)request.request().arguments().get("amount")).value()));
        return new Binding(spaces.owner(),demands);
    }
    private static Binding recipeWorkspaces(JobLeaseOwners owners,ValidatedRequest request,RunCorrelation run) {
        var job=owners.execution(request,run);
        if (InstalledCraft.ID.equals(request.request().capability()) && job.activity()==null)
            return new Binding(new Owner(job.id(),job.generation()),installedDemands(request));
        var exact=exactRecipe(job,request);
        if(exact!=null)return new Binding(new Owner(job.id(),job.generation()),exactRecipeDemands(request,exact),
                job.activity().current().assignmentExpiresTick());
        UUID world=request.context().scope().worldId();
        var source=((ContainerValue)request.request().arguments().get("source")).value();
        var target=((ContainerValue)request.request().arguments().get("destination")).value();
        var demands=new ArrayList<Demand>();
        addAxeDemands(demands,world,request,source);
        demands.add(new Demand(RecipeProduction.of(request.request().capability()).stock(world,source),RecipeProduction.of(request.request().capability()).inputs(((IntValue)request.request().arguments().get("amount")).value())));
        if(!RecipeProduction.of(request.request().capability()).axe())demands.add(new Demand(Resource.facility(world,source),1));
        if(RecipeProduction.of(request.request().capability()).axe() || !target.equals(source))demands.add(new Demand(Resource.facility(world,target),1));
        return new Binding(new Owner(job.id(),job.generation()),demands);
    }
    private static RecipeChoice exactRecipe(Jobs.Job job,ValidatedRequest request) {
        var step=job.activity()==null?null:job.activity().current();
        if(step==null || !step.exactChoice())return null;
        if(!step.invocation().equals(request.request()) || !job.origin().equals(request.context()))
            throw new SecurityException("Original exact recipe source and authority required");
        return step.choice().recipe();
    }
    private static boolean durablePlacement(Jobs.Job job,ValidatedRequest request) {
        var step=job.activity()==null?null:job.activity().current();
        return step!=null && step.integrated() && step.invocation().equals(request.request())
                && job.origin().equals(request.context());
    }
    private static List<Demand> installedDemands(ValidatedRequest bound) {
        var request=bound.request();
        if(!InstalledCraft.valid(request))throw new IllegalArgumentException("Installed lease binding");
        var order=InstalledCraft.order(request);
        var world=bound.context().scope().worldId();
        var demands=new ArrayList<Demand>();
        demands.add(new Demand(Resource.recipeSource(world,((ContainerValue)request.arguments().get("source")).value()),1));
        if(order.second()!=null)demands.add(new Demand(Resource.recipeSource(world,order.second()),1));
        demands.add(new Demand(Resource.facility(world,ResourceDelivery.destinationAddress(request)),1));
        if(order.table())demands.add(new Demand(Resource.table(world,InstalledCraft.worksite(request)),1));
        return List.copyOf(demands);
    }
    private static List<Demand> exactRecipeDemands(ValidatedRequest request,RecipeChoice choice) {
        UUID world=request.context().scope().worldId();
        var destination=((ContainerValue)request.request().arguments().get("destination")).value();
        var sources=ActivityRecipeEvidence.sources(request,choice).containers();
        List<Demand> demands=new ArrayList<>();
        for(var source:sources)demands.add(new Demand(Resource.recipeSource(world,source),1));
        if(!sources.contains(destination))demands.add(new Demand(Resource.facility(world,destination),1));
        if(choice.facility()!=null)demands.add(new Demand(Resource.table(world,choice.facility().reference()),1));
        return List.copyOf(demands);
    }
    /** Advisory owner inspection avoids consuming assignment generations for a known conflict. */
    public Result preflight(Jobs.Job job,ValidatedRequest request) {
        checkThread();UUID world=job.origin().scope().worldId();
        // A historical responsibility anchor is not the prospective worker. The real grant
        // must use the new durable assignment, especially after loss of the previous actor.
        ActorRef anchor=job.current()==null?job.responsible():job.current().worker();
        if(!anchor.equals(((ActorValue)request.request().arguments().get("actor")).value()))
            return new Result(Code.VALID,null,null,List.of(),0,0);
        Cuboid source=ResourceDelivery.sourceArea(request.request());
        ContainerRef destination=ResourceDelivery.destinationAddress(request.request());
        var exact=RecipeProduction.executable(request.request().capability())?exactRecipe(job,request):null;
        var demands=exact!=null?exactRecipeDemands(request,exact):InstalledCraft.ID.equals(request.request().capability()) ? installedDemands(request) :CraftingTablePlacement.is(request.request().capability()) ? placementDemands(request,durablePlacement(job,request)) : RecipeProduction.executable(request.request().capability())
                ? recipeDemands(world,request) : List.of(new Demand(sourceResource(world,request),((IntValue)request.request().arguments().get("amount")).value()),
                new Demand(Resource.space(world,source),1),new Demand(Resource.facility(world,destination),1));
        int inspected=0;
        for(Demand demand:demands) {
            Result current=leases.inspect(new Owner(job.id(),job.generation()),demand.resource(),job.origin());
            inspected+=current.inspected();
            if(!current.usable())return current;
            if(current.available()<demand.quantity())return new Result(Code.CONFLICT,Reason.TARGET_UNAVAILABLE,null,List.of(),current.available(),inspected);
        }
        return new Result(Code.VALID,null,null,List.of(),0,inspected);
    }
    /** Preflight coordination for an already durable assignment, before interpreter start. */
    public Result prepare(ValidatedRequest request,RunCorrelation correlation) {
        checkThread();
        Result allowed=admission.prepare(request,correlation);if(!allowed.usable())return allowed;
        Run run=runs.get(correlation.runId());
        if(run==null) {
            if(runs.size()>=maxRuns)return new Result(Code.REJECTED,Reason.BUDGET_EXHAUSTED,null,List.of(),0,0);
            run=new Run(request,correlation,bindings.bind(request,correlation));runs.put(correlation.runId(),run);
        }
        if(run.released || !run.request.equals(request) || !run.correlation.equals(correlation)
                || !run.binding.equals(bindings.bind(request,correlation)))
            return new Result(Code.REJECTED,Reason.AUTHORITY_DENIED,null,List.of(),0,0);
        if(!leases.ready())return new Result(Code.PENDING,leases.failure(),null,List.of(),0,0);
        if(run.acquisition==null){var acquired=acquire(run);if(acquired.code()==Code.PENDING)return acquired;}
        if(run.acquisition.group()==null)return run.acquisition;
        return leases.group(run.acquisition.group(),run.binding.owner(),request.context());
    }
    private Result acquire(Run run) {
        long ttl = run.binding.assignmentExpiresTick() == null ? duration
                : Math.min(duration, run.binding.assignmentExpiresTick() - ticks.getAsLong());
        if (ttl < 1) return new Result(Code.REJECTED, Reason.BUDGET_EXHAUSTED, null, List.of(), 0, 0);
        var result=leases.acquire(run.binding.owner(),run.binding.demands(),ttl,run.request.context());
        // An initial unavailable native observation creates no claims or effects. Keep
        // this same action pending within its existing waiting budget and reobserve.
        if(result.group()==null && (result.code()==Code.PENDING || result.code()==Code.REJECTED && result.reason()==Reason.TARGET_UNAVAILABLE))
            return new Result(Code.PENDING,result.reason(),null,List.of(),0,result.inspected());
        run.acquisition=result;return result;
    }
    public Result validate(ValidatedRequest request,RunCorrelation correlation) {
        Result group=prepare(request,correlation);
        if(!group.usable())return group;
        var pending=new HashSet<UUID>();
        // A native harvest or withdrawal has already removed these units. Only the original
        // receipt's pending consumption acknowledgement can cover its exact affected claims.
        for(Action action:actions.values())if(action.run.correlation.equals(correlation) && action.saved!=null
                && !action.current.terminal() && action.consuming!=null) {
            pending.add(action.consuming.id());
            for(var ingredient:action.ingredients)pending.add(ingredient.getKey().id());
        }
        for(Ref ref:group.leases()) {
            if(pending.contains(ref.id()) || pendingHarvestSource(correlation,ref))continue;
            Result valid=leases.validate(ref,request.context());if(!valid.usable())return valid;
        }
        return group;
    }
    public boolean released(UUID run) { checkThread();return !runs.containsKey(run); }
    @Override public ActionHandle startChild(ValidatedRequest child, RunCorrelation pin, PrimitiveRequirement operation,
                                              Map<String, Value> arguments, Budgets.Ledger usage,
                                              Procedure.Handoff handoff) {
        Objects.requireNonNull(handoff);
        var handle = start(child, pin, operation, arguments, usage);
        actions.get(handle.id()).handoff = handoff;
        return handle;
    }
    @Override public ActionHandle start(ValidatedRequest request,RunCorrelation correlation,
                                       PrimitiveRequirement primitive,Map<String,Value> arguments,Budgets.Ledger usage) {
        checkThread();Objects.requireNonNull(request);Objects.requireNonNull(correlation);
        actions.values().removeIf(a->a.current.terminal() && a.run.released);
        if(actions.size()>=maxHandles)throw new IllegalStateException("Lease action capacity");
        Run run=runs.get(correlation.runId());
        if(run==null) {
            if(runs.size()>=maxRuns)throw new IllegalStateException("Lease run capacity");
            run=new Run(request,correlation,bindings.bind(request,correlation));runs.put(correlation.runId(),run);
        }
        if(run.released || !run.request.equals(request) || !run.correlation.equals(correlation))
            throw new SecurityException("Changed lease execution");
        ActionHandle handle=new ActionHandle(UUID.randomUUID(),correlation.runId());
        actions.put(handle.id(),new Action(handle,run,primitive,arguments,usage,ticks.getAsLong()));return handle;
    }
    @Override public ActionReceipt poll(ActionHandle handle) {
        checkThread();Action action=get(handle);
        if(action.current.terminal() || action.polled==ticks.getAsLong())return action.current;
        action.polled=ticks.getAsLong();
        if(action.run.released)return fail(action,Reason.INTERRUPTED);
        if(action.polled<action.started || action.polled-action.started>waitingTicks)return fail(action,Reason.ACTION_TIMEOUT);
        Result allowed=admission.prepare(action.run.request,action.run.correlation);
        if(!allowed.usable())return allowed.code()==Code.PENDING?waitForPublication(action):fail(action,allowed.reason());
        if(leases.failure()!=null)return fail(action,leases.failure());
        if(!leases.ready())return waitForPublication(action);
        // A new research execution pin may supersede a run without changing the job generation.
        // Rebind against the current job owner before any further native effect or accounting.
        try {
            if(!action.run.binding.equals(bindings.bind(action.run.request,action.run.correlation)))
                return fail(action,Reason.AUTHORITY_DENIED);
        }catch(SecurityException denied){return fail(action,Reason.AUTHORITY_DENIED);}
        if(action.consumption!=null || action.oakConsumption!=null || action.ingredientConsumption!=null) {
            Result result=action.ingredientConsumption!=null
                    ? leases.consumedIngredient(action.consuming,action.run.request,action.run.correlation,action.ingredientConsumption,action.run.request.context())
                    : action.oakConsumption!=null
                    ? leases.consumedOakBlock(action.consuming,action.run.request,action.run.correlation,action.oakConsumption,action.run.request.context())
                    : leases.consumed(action.consuming,action.consumption,action.run.request.context());
            if(result.code()==Code.PENDING)return waitForPublication(action);
            if(!result.usable())return fail(action,result.reason());
            if(action.ingredientConsumption!=null && !action.ingredients.isEmpty()) {
                var next=action.ingredients.removeFirst();action.consuming=next.getKey();action.ingredientConsumption=next.getValue();
                action.current=map(action.saved,handle,false,null);return action.current;
            }
            action.current=map(action.saved,handle,true,action.saved.reason());return action.current;
        }
        Run run=action.run;
        if(run.acquisition==null) {
            var acquired=acquire(run);
            if(acquired.code()!=Code.PENDING)return fail(action,acquired.reason());
            return waitForPublication(action);
        }
        boolean harvestPending=action.nativeHandle!=null && delegate.harvestResultPending(action.nativeHandle);
        Result granted=harvestPending?leases.group(run.acquisition.group(),run.binding.owner(),run.request.context()):currentClaims(run);
        if(!granted.usable())return granted.code()==Code.PENDING?waitForPublication(action):fail(action,granted.reason());
        for(Ref ref:granted.leases()) {
            // The exact started harvest has already removed one block. Its result publication
            // is accounting only; group() above still checks owner, epoch, expiry and state.
            if(harvestPending && harvestSource(run,ref))continue;
            Result valid=leases.validate(ref,run.request.context());
            if(!valid.usable())return valid.code()==Code.PENDING?waitForPublication(action):fail(action,valid.reason());
        }
        var operation=GatewayPrimitives.instance().operation(action.primitive).orElse(null);
        if(operation==GatewayPrimitives.Operation.HARVEST_WHEAT
                || operation==GatewayPrimitives.Operation.HARVEST_NEXT_WHEAT
                || operation.shared()==GatewayPrimitives.Operation.HARVEST_NEXT_OAK_LOG) {
            for(Ref ref:granted.leases()) {
                Lease claim=leases.snapshot().leases().stream().filter(l->l.id().equals(ref.id())).findFirst().orElseThrow();
                if(!harvestPending && (claim.resource().item().equals("minecraft:mature_wheat") || claim.resource().logBlocks()) && claim.remaining()<1)
                    return fail(action,Reason.RESOURCE_MISSING);
            }
        }
        if (action.nativeHandle == null) {
            // Keep ordinary primitives on the start method observed by the native owner suites.
            action.nativeHandle = action.handoff == null
                    ? delegate.start(run.request, run.correlation, action.primitive, action.arguments, action.usage)
                    : delegate.startWithHandoff(run.request, run.correlation, action.primitive, action.arguments,
                            action.usage, action.handoff);
        }
        ActionReceipt answer=delegate.poll(action.nativeHandle);
        action.accounted=ticks.getAsLong();
        action.current=map(answer,handle,answer.terminal(),answer.reason());
        if(answer.terminal() && answer.reason()==null && (operation.shared()==GatewayPrimitives.Operation.WITHDRAW_OAK_LOG
                || operation==GatewayPrimitives.Operation.WITHDRAW_INGREDIENTS || operation==GatewayPrimitives.Operation.WITHDRAW_OAK_PLANKS || operation==GatewayPrimitives.Operation.WITHDRAW_AXE_INPUTS
                || operation==GatewayPrimitives.Operation.WITHDRAW_TABLE_PLANKS || operation==GatewayPrimitives.Operation.WITHDRAW_TABLE_ITEM)) {
            for(var receipt:answer.resourceReceipts())if(receipt.stage()==ResourceDelivery.Stage.WITHDRAW) {
                boolean exclusive=run.binding.demands().stream().anyMatch(d->d.resource().recipeSource());
                if(receipt.choice()!=null) {
                    if(!exclusive || !receipt.choice().root().equals(run.binding.owner().job())
                            || receipt.choice().generation()!=run.binding.owner().generation())
                        return fail(action,Reason.STALE_OBSERVATION);
                    continue;
                }
                if(exclusive && receipt.placement()!=null)continue;
                Ref matching=null;
                for(Ref ref:granted.leases()) {
                    Lease claim=leases.snapshot().leases().stream().filter(l->l.id().equals(ref.id())).findFirst().orElseThrow();
                    if(claim.resource().kind()==Kind.STOCK && claim.resource().slot()==-1 && claim.resource().item().equals(receipt.item().id()))matching=ref;
                }
                if(matching==null)return fail(action,Reason.REQUEST_INVALID);
                action.ingredients.add(Map.entry(matching,receipt));
            }
            if(!action.ingredients.isEmpty()) {
                var next=action.ingredients.removeFirst();action.saved=answer;action.consuming=next.getKey();action.ingredientConsumption=next.getValue();
                action.current=map(answer,handle,false,null);return action.current;
            }
        }
        if(answer.terminal() && operation.shared()==GatewayPrimitives.Operation.HARVEST_NEXT_OAK_LOG && answer.committedEffects()>0) {
            for(Ref ref:granted.leases()) {
                Lease claim=leases.snapshot().leases().stream().filter(l->l.id().equals(ref.id())).findFirst().orElseThrow();
                if(claim.resource().logBlocks()) {
                    action.saved=answer; action.consuming=ref; action.oakConsumption=action.nativeHandle.id();
                    Result recorded=leases.consumedOakBlock(ref,run.request,run.correlation,action.oakConsumption,run.request.context());
                    if(recorded.code()==Code.PENDING) { action.current=map(answer,handle,false,null); return action.current; }
                    if(!recorded.usable()) return fail(action,recorded.reason());
                }
            }
        }
        if(answer.terminal() && answer.reason()==null) {
            for(CropDelivery.CropReceipt receipt:answer.cropReceipts())
                if(receipt.stage()==CropDelivery.Stage.HARVEST) {
                    for(Ref ref:granted.leases()) {
                        Lease claim=leases.snapshot().leases().stream().filter(l->l.id().equals(ref.id())).findFirst().orElseThrow();
                        if(claim.resource().item().equals("minecraft:mature_wheat")) {
                            action.saved=answer;action.consuming=ref;action.consumption=receipt;
                            Result recorded=leases.consumed(ref,receipt,run.request.context());
                            if(recorded.code()==Code.PENDING) {
                                action.current=map(answer,handle,false,null);return action.current;
                            }
                            if(!recorded.usable())return fail(action,recorded.reason());
                        }
                    }
                }
        }
        return action.current;
    }
    private boolean harvestSource(Run run,Ref ref) {
        var source=sourceResource(run.request.context().scope().worldId(),run.request);
        return leases.snapshot().leases().stream().anyMatch(l->l.id().equals(ref.id())
                && l.owner().equals(run.binding.owner()) && l.resource().equals(source));
    }
    private boolean pendingHarvestSource(RunCorrelation correlation,Ref ref) {
        for(Action action:actions.values())if(action.run.correlation.equals(correlation) && !action.current.terminal()
                && action.nativeHandle!=null && delegate.harvestResultPending(action.nativeHandle)
                && harvestSource(action.run,ref))return true;
        return false;
    }
    /** Only a polled execution maintains its existing claim; idle/released runs still expire. */
    private Result currentClaims(Run run) {
        Result group=leases.group(run.acquisition.group(),run.binding.owner(),run.request.context());
        if(!group.usable())return group;
        long now=ticks.getAsLong();
        boolean due=false;
        for(Ref ref:group.leases()) {
            Lease row=leases.snapshot().leases().stream().filter(l->l.id().equals(ref.id())).findFirst().orElseThrow();
            long age=now-row.renewed();
            if(age<leases.settings().renewalInterval() || row.renewals()>=leases.settings().renewals())
                return group;
            due|=age>=Math.max(1,duration/2);
        }
        // The existing owner validates current authority, physical identity/stock,
        // interval and renewal cap, then publishes through its sole durable writer.
        // A pending acknowledgement uses the same action/ledger and original deadline.
        return due?leases.renew(group.leases(),duration,run.request.context()):group;
    }
    @Override public ActionReceipt cancel(ActionHandle handle) {
        checkThread();Action a=get(handle);if(a.current.terminal())return a.current;
        boolean harvestPending=a.nativeHandle!=null && delegate.nativeResultPending(a.nativeHandle);
        ActionReceipt receipt=a.nativeHandle==null?a.current:delegate.cancel(a.nativeHandle);
        a.current=map(receipt,handle,true,harvestPending || receipt.reason()==Reason.INTERRUPTED?Reason.INTERRUPTED:Reason.CANCELLED);releaseRun(handle.runId());return a.current;
    }
    public void releaseRun(UUID id) {
        checkThread();delegate.releaseRun(id);
        Run run=runs.get(id);if(run==null)return;run.released=true;drainRelease(run);
    }
    public void tick() {
        checkThread();
        for(Run run:List.copyOf(runs.values())) {
            if(run.released) { drainRelease(run);if(!leases.ready())return; }
        }
    }
    public Result group(UUID runId,TrustedContext caller) {
        checkThread();Run run=runs.get(runId);
        if(run==null || run.acquisition==null)throw new SecurityException("No scoped lease group");
        return leases.group(run.acquisition.group(),run.binding.owner(),caller);
    }
    public int retainedActions(){checkThread();return actions.size();}
    private void drainRelease(Run run) {
        if(!leases.ready())return;
        if(run.acquisition==null || run.acquisition.group()==null) { runs.remove(run.correlation.runId());return; }
        Result group=leases.group(run.acquisition.group(),run.binding.owner(),run.request.context());
        List<Ref> refs=group.usable()?group.leases():run.acquisition.leases();
        if(refs.isEmpty()){runs.remove(run.correlation.runId());return;}
        Result released=leases.release(refs,run.request.context());
        if(released.code()==Code.RELEASED || released.code()==Code.STALE)runs.remove(run.correlation.runId());
    }
    private ActionReceipt waitForPublication(Action a) {
        long elapsed=ticks.getAsLong()-a.started;
        if(elapsed<0 || elapsed>waitingTicks)return fail(a,Reason.ACTION_TIMEOUT);
        try {
            // This wait belongs to the original action, not a fresh execution allowance.
            if(a.nativeHandle==null || a.saved!=null)
                a.usage.debit(Budgets.Kind.ELAPSED_TICKS,Math.max(0,ticks.getAsLong()-a.accounted));
            a.usage.debit(Budgets.Kind.INSTRUCTIONS,1);a.accounted=ticks.getAsLong();
        }catch(Budgets.Exhausted exhausted){return fail(a,Reason.BUDGET_EXHAUSTED);}
        return a.current;
    }
    private ActionReceipt fail(Action a,Reason reason) {
        if(Boolean.getBoolean("cognitivecraft.gametest.trace") || Boolean.getBoolean("cognitivecraft.navigation.trace"))
            System.out.println("CognitiveCraft LEASE_GATE rejected run="+a.handle.runId()+" primitive="+a.primitive
                    +" reason="+reason+" nativeStarted="+(a.nativeHandle!=null)+" tick="+ticks.getAsLong()
                    +" started="+a.started+" grantRequested="+(a.run.acquisition!=null && a.run.acquisition.group()!=null)
                    +" "+leases.publicationTrace()+" claims="+leases.snapshot().leases().stream().filter(l->l.owner().equals(a.run.binding.owner()))
                    .map(l->l.resource().kind()+":"+l.resource().item()+" remaining="+l.remaining()+" expires="+l.expires()
                            +" renewed="+l.renewed()+" renewals="+l.renewals()+" state="+l.state()+" reason="+l.reason()).toList());
        ActionReceipt evidence=a.current;
        boolean harvestPending=a.nativeHandle!=null && delegate.nativeResultPending(a.nativeHandle);
        if(a.nativeHandle!=null) {
            ActionReceipt stopped=delegate.cancel(a.nativeHandle);
            if(stopped.committedEffects()>=evidence.committedEffects())evidence=stopped;
        }
        a.current=map(evidence,a.handle,true,harvestPending || evidence.reason()==Reason.INTERRUPTED?Reason.INTERRUPTED:reason==null?Reason.ACTION_FAILED:reason);releaseRun(a.handle.runId());return a.current;
    }
    private static ActionReceipt map(ActionReceipt r,ActionHandle handle,boolean terminal,Reason reason) {
        return new ActionReceipt(handle,terminal,r.committedEffects(),r.cropReceipts(),reason,
                reason==null?r.result():null,reason==null?r.observation():null,r.resourceReceipts());
    }
    public static Resource sourceResource(UUID world,ValidatedRequest request) {
        if(CraftingTablePlacement.is(request.request().capability()))return new Resource(world,Kind.STOCK,
                ResourceLeases.point(((ContainerValue)request.request().arguments().get("source")).value()),ResourceDelivery.CRAFTING_TABLE.id(),-1);
        if(InstalledCraft.ID.equals(request.request().capability()))
            return Resource.recipeSource(world,((ContainerValue)request.request().arguments().get("source")).value());
        if(RecipeProduction.executable(request.request().capability()))
            return RecipeProduction.of(request.request().capability()).stock(world,((ContainerValue)request.request().arguments().get("source")).value());
        Cuboid source=ResourceDelivery.sourceArea(request.request());
        return LogAcquisition.is(request.request().capability()) ? LogAcquisition.blocks(world,request.request().capability(),source) : Resource.crops(world,source);
    }
    private static List<Demand> recipeDemands(UUID world,ValidatedRequest request) {
        var source=((ContainerValue)request.request().arguments().get("source")).value();
        var target=((ContainerValue)request.request().arguments().get("destination")).value();
        var result=new ArrayList<Demand>();addAxeDemands(result,world,request,source);result.add(new Demand(RecipeProduction.of(request.request().capability()).stock(world,source),
                RecipeProduction.of(request.request().capability()).inputs(((IntValue)request.request().arguments().get("amount")).value())));
        if(!RecipeProduction.of(request.request().capability()).axe())result.add(new Demand(Resource.facility(world,source),1));
        if(RecipeProduction.of(request.request().capability()).axe() || !source.equals(target))result.add(new Demand(Resource.facility(world,target),1));return List.copyOf(result);
    }
    private static List<Demand> placementDemands(ValidatedRequest request,boolean durable) {
        var source=((ContainerValue)request.request().arguments().get("source")).value();var world=request.context().scope().worldId();
        if(durable || request.request().heldTable())return List.of(new Demand(Resource.recipeSource(world,source),1),
                new Demand(Resource.space(world,CraftingTablePlacement.workspace(request.request())),1));
        return List.of(new Demand(sourceResource(world,request),1),new Demand(Resource.facility(world,source),1),
                new Demand(Resource.space(world,CraftingTablePlacement.workspace(request.request())),1));
    }
    private static void addAxeDemands(List<Demand> demands,UUID world,ValidatedRequest request,ContainerRef source) {
        var d=RecipeProduction.of(request.request().capability());if(!d.axe())return;
        demands.add(new Demand(d.secondaryStock(world,source),d.secondaryInputs(((IntValue)request.request().arguments().get("amount")).value())));
        demands.add(new Demand(Resource.table(world,((FacilityValue)request.request().arguments().get("table")).value()),1));
    }
    private Action get(ActionHandle handle) {
        Action action=actions.get(handle.id());
        if(action==null || !action.handle.equals(handle))throw new IllegalArgumentException("Unknown lease action");
        return action;
    }
    private void checkThread(){if(Thread.currentThread()!=thread)throw new IllegalStateException("Lease gateway game thread");}
}
