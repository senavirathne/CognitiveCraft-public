package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.production.*;
import dev.aivillages.core.kernel.runtime.activity.*;
import dev.aivillages.core.kernel.production.planning.PlanningModel;
import java.nio.file.Path;
import java.time.*;
import java.util.concurrent.CompletableFuture;
import org.junit.jupiter.api.io.TempDir;
import java.util.*;
import org.junit.jupiter.api.Test;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.ResourceDelivery.Stage;
import static org.junit.jupiter.api.Assertions.*;

class InstalledCraftTest {
    private final String dim="minecraft:overworld";
    private final ActorRef worker=new ActorRef(UUID.randomUUID(),UUID.randomUUID(),dim);
    private final ContainerRef from=new ContainerRef(dim,3,3,3), to=new ContainerRef(dim,5,3,3);
    private final TrustedContext owner=new TrustedContext(new PrincipalRef(UUID.randomUUID()),
            new ScopeRef(UUID.randomUUID(),UUID.randomUUID()));
    private final UUID root=UUID.randomUUID(), run=UUID.randomUUID(), attempt=UUID.randomUUID();
    private final RecipeChoice.ItemKey input=new RecipeChoice.ItemKey("example:supplied","{}");
    private final RecipeChoice.ItemKey output=new RecipeChoice.ItemKey("example:product","{}");

    private RecipeChoice choice() {
        var grid=List.of(input,RecipeChoice.ItemKey.EMPTY,RecipeChoice.ItemKey.EMPTY,RecipeChoice.ItemKey.EMPTY);
        var batches=new ArrayList<RecipeChoice.Batch>();
        for (int i=2;i>0;i--) batches.add(new RecipeChoice.Batch(grid,
                List.of(new RecipeChoice.Binding(0,from,6,i,input))));
        return new RecipeChoice(InstalledCraft.CHOICE,"example:independent","1".repeat(64),RecipeChoice.RUNTIME,
                0,2,2,batches,output,9,11,List.of());
    }
    private ValidatedRequest bound() {
        var args=Map.<String,Value>of("actor",new ActorValue(worker),"amount",new IntValue(11),
                "batches",new IntValue(2),"worksite",new FacilityValue(new FacilityRef(dim,3,3,3)),
                "source",new ContainerValue(from),"destination",new ContainerValue(to),
                "order",InstalledCraft.Order.of(choice(),null));
        return new ValidatedRequest(new CapabilityRequest(InstalledCraft.ID,args),owner,new ObservationRef(root,42,dim));
    }
    @Test void onlyStoredCommitmentsRoundTripAndV1IsUnchanged() {
        var request=bound().request();
        String text=RequestCodec.encode(request);
        assertEquals(request,assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(text)).request());
        assertInstanceOf(RequestCodec.Invalid.class,RequestCodec.decode(text));
        assertInstanceOf(RequestCodec.Invalid.class,RequestCodec.decodeStored(text.replace("\"value\":11","\"value\":8")));
        assertInstanceOf(RequestCodec.Invalid.class,RequestCodec.decodeStored(text.replace("example:product","minecraft:air")));
        assertEquals(choice(),RecipeChoice.fromCanonical(choice().canonical()));
        assertEquals(7,choice().quantities().surplus());
        assertThrows(IllegalArgumentException.class,()->new RecipeTransaction.Snapshot(choice().recipe(),"2".repeat(64),0,1,9,0));
        assertThrows(IllegalArgumentException.class,()->new RecipeTransaction.Snapshot(OakPlankProduction.RECIPE,"2".repeat(64),0,1,9,0));
        assertFalse(RecipeProduction.permits(OakPlankProduction.ID,GatewayPrimitives.Operation.CRAFT_BATCH));
        assertFalse(RecipeProduction.permits(InstalledCraft.ID,GatewayPrimitives.Operation.CRAFT_OAK_PLANKS));
    }
    @Test void rejectsSiblingSourceAndSelectionSwap() {
        var exact=InstalledCraft.exact(bound());
        assertEquals(choice().digest(),RecipeChoicePlan.propose(root,1,exact,choice()).choiceDigest());
        var args=new HashMap<>(exact.request().arguments());
        args.put("source",new ContainerValue(to));
        var sibling=new ValidatedRequest(new CapabilityRequest(InstalledCraft.CHOICE,args),owner,exact.observation());
        assertThrows(IllegalArgumentException.class,()->RecipeChoicePlan.propose(root,1,sibling,choice()));
        var current=choice();
        var other=new RecipeChoice(InstalledCraft.CHOICE,current.recipe(),"8".repeat(64),RecipeChoice.RUNTIME,
                0,2,2,current.batches(),output,9,11,List.of());
        assertThrows(IllegalArgumentException.class,()->RecipeChoicePlan.propose(root,1,exact,other));
    }
    @Test void strictPrefixNoCreditForCraftOrReplayedDeposit() {
        var bound=bound();
        var rows=new ArrayList<ResourceDelivery.Receipt>();
        String previous="0".repeat(64);
        for(int i=0;i<2;i++) {
            UUID batch=UUID.randomUUID();
            for(Stage phase:List.of(Stage.WITHDRAW,Stage.CRAFT,Stage.DEPOSIT)) {
                String after=RecipeTransaction.fingerprint("state"+rows.size());
                var proof=new ResourceDelivery.ChoiceWitness(root,run,attempt,1,choice().digest(),i,UUID.randomUUID(),previous,after);
                long n=phase==Stage.WITHDRAW?1:phase==Stage.CRAFT || i==0?9:2;
                rows.add(ActivityRecipeEvidence.receipt(bound,UUID.randomUUID(),run,UUID.randomUUID(),batch,phase,n,proof));
                previous=after;
                assertEquals(phase==Stage.DEPOSIT?(i==0?9:11):9*i,ResourceDelivery.quantity(bound,run,rows));
            }
        }
        assertTrue(ResourceDelivery.completed(bound,run,List.of(),rows));
        assertFalse(ResourceDelivery.completed(bound,UUID.randomUUID(),List.of(),rows));
        var last=rows.getLast();
        rows.set(5,rows.get(2));
        assertFalse(ResourceDelivery.completed(bound,run,List.of(),rows));
        rows.set(5,ActivityRecipeEvidence.receipt(bound,last.receiptId(),run,last.operationId(),last.batchId(),Stage.DEPOSIT,9,last.choice()));
        assertFalse(ResourceDelivery.completed(bound,run,List.of(),rows));
        rows.set(5,last);
        Collections.swap(rows,0,1);
        assertFalse(ResourceDelivery.completed(bound,run,List.of(),rows));
    }

    @Test void planCheckpointRestoresTheExactCommitmentAndOriginalBudget(@TempDir Path world) throws Exception {
        var clock=Clock.fixed(Instant.ofEpochMilli(100),ZoneOffset.UTC);
        var limits=OakPlankProduction.executionLimits(clock.millis()).total();
        var bound=bound();
        try(var journal=JobJournal.open(world,owner.scope().worldId())) {
            var store=new JobLifecycleStore(journal.snapshot(),(before,after)->{
                try {return CompletableFuture.completedFuture(journal.replace(before,after));}
                catch(java.io.IOException failure){return CompletableFuture.failedFuture(failure);}
            },JobLifecycleStore.privateJobs((actor,caller)->worker.equals(actor) && caller.equals(owner)),
                    cancellation->fail("Unexpected cancellation"),PlanningGoals.catalog(),new RequestEnvironment() {
                        public boolean enrolled(ActorRef actor,TrustedContext caller){return worker.equals(actor) && caller.equals(owner);}
                        public boolean loaded(Cuboid bounds,ObservationRef witness){return true;}
                        public boolean available(ContainerRef address,ObservationRef witness){return true;}
                    },clock,Jobs.Settings.defaults(),false);
            var admitted=store.createProductionActivity(root,bound.request(),owner,bound.observation(),limits,
                    ActivityPayload.MAX_STEPS,null,null,null,true,false,null);
            assertTrue(admitted.accepted(),admitted.toString());
            store.tick();
            var job=store.query(root,owner);
            var pin=new PlanningModel.MethodPin(InstalledCraft.CHOICE,"2".repeat(64),choice().semanticFingerprint(),true);
            var decision=new ProductionActivityPlanner().installed(job,choice(),pin,
                    new PlanningModel.Cost(10,3,100),store.remainingAllowance(root,owner));
            var control=job.activity().production();
            var next=control.prepared(control.memory(),decision.plan(),decision.proposal().id(),decision.coveredActions());
            assertEquals(Outcomes.Reason.UNSUPPORTED_PRIMITIVE,store.prepareActivity(decision.proposal(),owner,next).reason());
            store.activityAdapter(new ActivityRuntime.SemanticAdapter() {
                public ActivityRuntime.Validation validate(ActivityPayload.Choice c,ActivityPayload.Quantities q,CapabilityRequest r) {
                    throw new AssertionError("Wrong admission path");
                }
                public ActivityRuntime.Validation validate(Jobs.Job original,ValidatedRequest invocation,
                        ActivityPayload.Choice c,ActivityPayload.Quantities q) {
                    assertEquals(job,original);
                    assertEquals(bound,invocation);
                    assertEquals(choice(),c.recipe());
                    return ActivityRuntime.Validation.VALID;
                }
                public Jobs.StoppedObservation observeStopped(Jobs.StoppedContext original,ActivityPayload.Choice c) {
                    throw new AssertionError("Unstarted activity");
                }
            });
            var change=store.prepareActivity(decision.proposal(),owner,next);
            assertTrue(change.accepted(),change.toString());
            store.tick();
        }
        try(var journal=JobJournal.open(world,owner.scope().worldId())) {
            assertFalse(journal.readOnly());
            var job=journal.snapshot().jobs().getFirst();
            assertEquals(root,job.id());
            assertEquals(bound,job.request());
            assertEquals(limits,job.allowance());
            assertEquals(2,job.activity().production().plan().actions().size());
            assertEquals(0,job.fulfilled());
            assertEquals(choice(),job.activity().current().choice().recipe());
        }
    }
}
