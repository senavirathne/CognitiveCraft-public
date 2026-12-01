package dev.aivillages.core.kernel.interaction;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.JobJournal;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.StickProduction;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.runtime.activity.ActivityPayload;
import dev.aivillages.core.kernel.runtime.activity.ActivityRuntime;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static dev.aivillages.core.kernel.production.planning.PlanningModel.*;
import static org.junit.jupiter.api.Assertions.*;

final class AssistanceRuntimeAdapterTest {
    private static final RecipeChoice.ItemKey PLANK=new RecipeChoice.ItemKey("minecraft:oak_planks","{}");
    private static final RecipeChoice.ItemKey STICK=new RecipeChoice.ItemKey("minecraft:stick","{}");
    private static final String HASH="a".repeat(64);
    @TempDir Path world;

    @Test void changedRootWrongPrincipalAndStaleQuestionCannotTriggerARecheck() {
        var f=new Fixture();
        var waiting=f.waiting();
        var q=waiting.assistance().dialogue().questionId();
        assertNull(AssistanceRuntimeAdapter.request(waiting,f.caller,UUID.randomUUID(),1,1100,2,HASH));
        assertNull(AssistanceRuntimeAdapter.request(waiting,f.caller,q,2,1100,2,HASH));
        assertNull(AssistanceRuntimeAdapter.request(waiting,new TrustedContext(new PrincipalRef(UUID.randomUUID()),f.caller.scope()),q,1,1100,2,HASH));
        var another=f.job(UUID.randomUUID(),waiting.revision(),waiting.generation(),waiting.assistance());
        assertNull(AssistanceRuntimeAdapter.request(another,f.caller,q,1,1100,2,HASH));
        assertNotNull(f.check(waiting));
    }

    @Test void duplicateSignalAndFalseClaimDoNotAdvanceTheOriginalRoot() {
        var f=new Fixture();
        var root=f.waiting();
        var result=AssistanceRuntimeAdapter.review(root,f.check(root),f.pin,f.frame(root,0,1100),2,HASH,null);
        assertNotNull(result);
        assertFalse(result.resumes());
        assertTrue(AssistanceRuntimeAdapter.allows(root,result,null,f.limits,1100));
        assertEquals(2L,result.next().dialogue().dialogueRevision());
        var saved=f.job(root.id(),root.revision()+1,root.generation(),result.next());
        assertFalse(AssistanceRuntimeAdapter.allows(saved,result,null,f.limits,1200));
        assertNull(f.check(saved));
        assertEquals(root.allowance(),saved.allowance());
        assertEquals(root.usage(),saved.usage());
        assertEquals(0,saved.fulfilled());
    }

    @Test void nativeProposalCannotResetSpentBudgetOrChangeOriginalDeadline() {
        var f=new Fixture();
        var root=f.waiting();
        var check=f.check(root);
        var frame=f.frame(root,2,1100);
        var proposal=new ProductionActivityPlanner().propose(root,frame,Memory.empty(),f.limits,ignored -> true).proposal();
        assertNotNull(proposal);
        var review=AssistanceRuntimeAdapter.review(root,check,f.pin,frame,2,HASH,proposal);
        assertNotNull(review);
        assertTrue(review.resumes());
        assertTrue(AssistanceRuntimeAdapter.allows(root,review,proposal,f.limits,1100));
        assertFalse(AssistanceRuntimeAdapter.allows(root,review,proposal,new Budgets.Limits(Map.of(Budgets.Kind.TRAVEL_BLOCKS,0L),f.limits.deadlineEpochMillis()),1100));
        var changed=new ActivityRuntime.Proposal(proposal.version(),proposal.id(),proposal.root(),proposal.expected(),proposal.token(),
                proposal.request(),proposal.artifact(),proposal.choice(),proposal.quantities(),
                new Budgets.Limits(proposal.allowance().maxima(),proposal.allowance().deadlineEpochMillis()+1),
                proposal.plannedSteps(),proposal.integrated(),proposal.goalCredit());
        assertFalse(AssistanceRuntimeAdapter.allows(root,review,changed,f.limits,1100));
        assertNull(AssistanceRuntimeAdapter.review(root,check,new AssistanceRuntimeAdapter.Source(f.pin.storage(),2,HASH),frame,2,HASH,proposal));
    }

    @Test void currentJournalRestoresQuestionWithoutReplayingItsPendingDelivery() throws Exception {
        var f=new Fixture();
        var root=f.waiting();
        try (var journal=JobJournal.open(world,f.caller.scope().worldId())) {
            journal.replace(journal.snapshot(),new Jobs.Snapshot(f.caller.scope().worldId(),1,List.of(root),List.of()));
        }
        try (var journal=JobJournal.open(world,f.caller.scope().worldId())) {
            assertFalse(journal.readOnly());
            var read=journal.snapshot().jobs().getFirst();
            assertEquals(root.id(),read.id());
            assertEquals(root.assistance().dialogue().digest(),read.assistance().dialogue().digest());
            assertNull(f.check(read));
            var restored=AssistanceRuntimeAdapter.restore(read,f.pin,1100);
            assertNotNull(restored);
            assertEquals(2L,restored.dialogue().dialogueRevision());
            assertEquals(root.assistance().dialogue().deliveredMessageIds(),restored.dialogue().deliveredMessageIds());
            assertNull(restored.dialogue().pendingPrompt());
        }
    }

    private static final class Fixture {
        final TrustedContext caller=new TrustedContext(new PrincipalRef(UUID.randomUUID()),new ScopeRef(UUID.randomUUID(),UUID.randomUUID()));
        final ActorRef actor=new ActorRef(UUID.randomUUID(),UUID.randomUUID(),"minecraft:overworld");
        final ContainerRef input=new ContainerRef(actor.dimension(),0,64,0), output=new ContainerRef(actor.dimension(),2,64,0);
        final AssistanceRuntimeAdapter.Source pin=new AssistanceRuntimeAdapter.Source(UUID.randomUUID(),1,HASH);
        final Budgets.Limits limits=new Budgets.Limits(Map.of(Budgets.Kind.TRAVEL_BLOCKS,128L,
                Budgets.Kind.ATTEMPTED_EFFECTS,16L,Budgets.Kind.ELAPSED_TICKS,2400L),10000);
        final ValidatedRequest request=new ValidatedRequest(new CapabilityRequest(StickProduction.ID,Map.of("actor",new ActorValue(actor),
                "amount",new IntValue(4),"source",new ContainerValue(input),"destination",new ContainerValue(output))),
                caller,new ObservationRef(UUID.randomUUID(),1,actor.dimension()));
        final ActivityPayload activity=ActivityPayload.initial(StickProduction.ID,ActivityPayload.MAX_STEPS)
                .planning(ActivityPayload.ProductionControl.initial(null,null,null,true,false));

        Jobs.Job job(UUID id,long revision,long generation,AssistanceRuntimeAdapter.Wait wait) {
            return new Jobs.Job(id,id,revision,request,null,List.of(),List.of(),Jobs.State.WAITING,null,null,limits,
                    Map.of(Budgets.Kind.ELAPSED_TICKS,2L),generation,List.of(),List.of(),null,activity,wait);
        }
        Jobs.Job waiting() {
            var root=job(UUID.randomUUID(),1,0,null);
            var wait=AssistanceRuntimeAdapter.open(root,frame(root,0,1000),pin,64,2,HASH,1,
                    Map.of(PLANK,new PlanningExplanationAdapter.ItemDescriptor(PLANK.id(),PLANK.componentDigest())));
            assertNotNull(wait);
            assertTrue(AssistanceRuntimeAdapter.canInstall(root,wait,1000));
            return job(root.id(),2,1,wait);
        }
        AssistanceRuntimeAdapter.Check check(Jobs.Job root) {
            return AssistanceRuntimeAdapter.request(root,caller,root.assistance().dialogue().questionId(),1,1100,2,HASH);
        }
        Snapshot frame(Jobs.Job job,long planks,long now) {
            var policy=new Policy(actor,Set.of(actor),Set.of(input),Set.of(output),Set.of(),input,null,false,false,0,16);
            var goal=new Goal(Mode.MAKE_NEW,STICK,4,output,policy);
            var cap=new CapabilityId(StickProduction.ID.name(),2);
            var profile=new RecipeProfile(StickProduction.RECIPE,cap,List.of(List.of(PLANK),List.of(PLANK)),STICK,
                    HASH,new MethodPin(cap,HASH,HASH,true),new Cost(2,3,20));
            var stock=planks==0 ? List.<Stock>of() : List.of(new Stock("source:0",new Location(input,null,0),PLANK,planks,
                    planks,0,null,List.of(),Eligibility.NONE,Availability.PRESENT,true,true,2,1));
            return new Snapshot(SCHEMA,caller.scope().worldId(),job.id(),job.revision(),caller,
                    new Owner(caller.principal().id(),actor,job.generation(),true,false,false,false),goal,output,0,
                    ProductionActivityPlanner.budget(job),now,1,stock,List.of(),List.of(profile),null,List.of(),Set.of(Kind.PRODUCE),
                    List.of(),true,false,0);
        }
    }
}
