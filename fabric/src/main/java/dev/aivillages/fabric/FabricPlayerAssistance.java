package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Contracts.AuthorityPolicy;
import dev.aivillages.core.kernel.Contracts.ContainerRef;
import dev.aivillages.core.kernel.Contracts.ContainerValue;
import dev.aivillages.core.kernel.Contracts.Effect;
import dev.aivillages.core.kernel.Contracts.IntValue;
import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.JobLifecycleStore;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.Outcomes.Reason;
import dev.aivillages.core.kernel.ResourceLeases;
import dev.aivillages.core.kernel.interaction.AssistanceRuntimeAdapter;
import dev.aivillages.core.kernel.interaction.PlanningExplanationAdapter.ItemDescriptor;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.production.planning.PlanningModel.Snapshot;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;
import dev.aivillages.fabric.storage.StorageRegistration;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerPlayer;

import java.time.Clock;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Function;
import java.util.function.Predicate;
import java.util.function.Supplier;

final class FabricPlayerAssistance {
    private final FabricGatewayWorld world;
    private final JobLifecycleStore jobs;
    private final AuthorityPolicy authority;
    private final Clock clock;
    private final Supplier<StorageRegistration> storage;
    private final Function<ServerPlayer,TrustedContext> contexts;
    private final Predicate<Jobs.Job> settled;

    FabricPlayerAssistance(FabricGatewayWorld world, JobLifecycleStore jobs, AuthorityPolicy authority, Clock clock,
                           Supplier<StorageRegistration> storage, Function<ServerPlayer,TrustedContext> contexts,
                           Predicate<Jobs.Job> settled) {
        this.world=world;
        this.jobs=jobs;
        this.authority=authority;
        this.clock=clock;
        this.storage=storage;
        this.contexts=contexts;
        this.settled=settled;
    }

    boolean consider(Jobs.Job root, Snapshot frame) {
        var control=root.activity().production();
        var address=source(root);
        if (root.assistance()!=null || control.acquisition()!=null || control.additionalSource()!=null
                || control.allowsHeldSticks() || control.groupedOriginalPlanks() || address.equals(frame.activeDestination())
                || frame.recipes().stream().noneMatch(r -> r.result().equals(frame.goal().item()))) return false;
        var actual=observeSource(root,online(root));
        if (actual==null) return false;
        var items=new HashMap<RecipeChoice.ItemKey,ItemDescriptor>();
        for (var r : frame.recipes()) for (var alternatives : r.cells()) for (var item : alternatives)
            if (ResourceLeases.supportedStockItem(item.id())) items.put(item,new ItemDescriptor(item.id(),item.componentDigest()));
        if (items.size()>16) return false;
        long travel=frame.stock().stream().filter(row -> address.equals(row.location().container()))
                .mapToLong(row -> row.travelCost()).max().orElse(frame.recipes().getFirst().allowance().travel());
        var wait=AssistanceRuntimeAdapter.open(root,frame,actual.identity(),actual.capacity(),travel,actual.inventoryRevision(),world.tick(),items);
        if (wait==null) return false;
        cut(NativeCutPoints.Point.ASSISTANCE_BEFORE_WAITING_WRITE,root);
        return jobs.waitForAssistance(root.id(),root.guard(),root.origin(),wait,() -> notify(root,null)).accepted();
    }

    boolean tick(Jobs.Job root) {
        var dialogue=root.assistance().dialogue();
        if (clock.millis()>=dialogue.expiresMillis())
            return jobs.transition(root.id(),root.guard(),Jobs.State.FAILED,Reason.BUDGET_EXHAUSTED,root.origin()).accepted();
        if (!dialogue.needsOwnerRevalidation() || world.tick()%20!=0 || !settled.test(root)) return false;
        var current=observeSource(root,online(root));
        return current!=null && jobs.restoreAssistance(root.id(),root.guard(),root.origin(),current.identity()).accepted();
    }

    String status(ServerPlayer player, UUID id) {
        var root=jobs.query(id,contexts.apply(player));
        if (!root.waitingForAssistance() || !owner(root,player)) return "Assistance unavailable for this activity";
        if (observeSource(root,player)==null) return "Assistance awaiting an authorized original storage observation";
        return root.assistance().dialogue().needsOwnerRevalidation() ? "Assistance awaiting owner revalidation" : question(root);
    }

    String reply(ServerPlayer player, UUID id, UUID question, long revision, FabricProductionActivities production) {
        var context=contexts.apply(player);
        if (!jobs.ready()) return "Assistance is awaiting the Job journal";
        var root=jobs.query(id,context);
        if (!owner(root,player) || !AssistanceRuntimeAdapter.addressed(root,context,question,revision,clock.millis()))
            return "Assistance reply refused for this question";
        var current=observeSource(root,player);
        if (current==null || !settled.test(root)) return "Assistance awaiting an authorized original storage observation";
        var check=AssistanceRuntimeAdapter.request(root,context,question,revision,clock.millis(),world.tick(),current.inventoryRevision());
        if (check==null) return "Assistance waiting before the next inventory check";

        Snapshot frame;
        ProductionActivityPlanner.Decision decision;
        cut(NativeCutPoints.Point.ASSISTANCE_BEFORE_REOBSERVATION,root);
        try {
            frame=production.observe(root);
            decision=production.propose(root,frame);
        } catch (IllegalArgumentException | IllegalStateException unavailable) {
            return "Assistance awaiting current production observations";
        }
        var review=AssistanceRuntimeAdapter.review(root,check,current.identity(),frame,world.tick(),
                current.inventoryRevision(),decision.proposal());
        if (review==null) return "Assistance reply refused for this question";
        Jobs.Change change;
        if (review.resumes()) {
            var next=root.activity().production().prepared(decision.model().memory(),decision.plan(),decision.proposal().id(),decision.coveredActions());
            change=jobs.prepareAssistedActivity(decision.proposal(),context,next,review,
                    () -> notify(root,"Assistance CONTINUING root="+id+" remaining="+remaining(root)));
        } else {
            change=jobs.recordAssistanceObservation(id,root.guard(),context,review,() -> notify(root,null));
        }
        return change.accepted() ? "Assistance inventory check pending" : "Assistance inventory check refused";
    }

    boolean permitsWithdrawal(Jobs.Job root, ContainerRef original) {
        var player=online(root);
        var actor=world.recipeActor(root.responsible());
        if (!source(root).equals(original) || !owner(root,player) || actor==null) return false;
        try {
            return storage.get().permitsAssistedWithdrawal(player,actor,root.responsible().citizenId(),original,root.assistance().source());
        } catch (SecurityException | IllegalStateException unavailable) {
            return false;
        }
    }

    private StorageRegistration.AssistanceSource observeSource(Jobs.Job root, ServerPlayer player) {
        if (!owner(root,player) || !authority.currentlyAllows(root.responsible(),Effect.OBSERVE,root.origin())) return null;
        var actor=world.recipeActor(root.responsible());
        if (actor==null) return null;
        try {
            var pin=root.assistance()==null ? null : root.assistance().source();
            return storage.get().assistance(player,actor,root.responsible().citizenId(),source(root),pin);
        } catch (SecurityException | IllegalStateException unavailable) {
            return null;
        }
    }

    private void notify(Jobs.Job before, String message) {
        var root=jobs.query(before.id(),before.origin());
        var player=online(root);
        if (observeSource(root,player)==null) return;
        var point=NativeCutPoints.Point.ASSISTANCE_CONTINUATION_ACKNOWLEDGED;
        if (message==null && root.waitingForAssistance()) {
            message=question(root);
            point=NativeCutPoints.Point.ASSISTANCE_BEFORE_QUESTION_DELIVERY;
        }
        if (message==null) return;
        cut(point,root);
        player.sendSystemMessage(Component.literal(message));
    }

    private static void cut(NativeCutPoints.Point point, Jobs.Job root) {
        NativeCutPoints.reach(point,root.id(),root.current()==null ? null : root.current().id(),root.generation());
    }

    private ServerPlayer online(Jobs.Job root) {
        return world.level().players().stream().filter(p -> p.getUUID().equals(root.origin().principal().id())).findFirst().orElse(null);
    }
    private boolean owner(Jobs.Job root, ServerPlayer player) {
        return player!=null && !player.hasDisconnected() && player.isAlive() && !player.isSpectator()
                && player.level()==world.level() && root.origin().equals(contexts.apply(player));
    }
    private static ContainerRef source(Jobs.Job root) {
        return ((ContainerValue)root.request().request().arguments().get("source")).value();
    }
    private static long remaining(Jobs.Job root) {
        return ((IntValue)root.request().request().arguments().get("amount")).value()-root.fulfilled();
    }
    private static String question(Jobs.Job root) {
        var wait=root.assistance();
        var dialogue=wait.dialogue();
        var blocker=(Map<?,?>)dialogue.question().body().get("blocker");
        var requirements=(List<?>)blocker.get("requirements");
        var point=source(root);
        String shortage=requirements.isEmpty() ? " current production path unavailable"
                : " missing="+((Map<?,?>)requirements.getFirst()).get("missing")+" item="+wait.item().registryId()
                        +" storage="+wait.source().storage()+" at="+point.x()+","+point.y()+","+point.z();
        return "Assistance WAITING_FOR_PLAYER root="+root.id()+" question="+dialogue.questionId()+" revision="+dialogue.dialogueRevision()
                +" remaining="+remaining(root)+shortage+" Check after supplying the items with /aivillage kernel assistance "
                +root.id()+" "+dialogue.questionId()+" "+dialogue.dialogueRevision()+" done";
    }
}
