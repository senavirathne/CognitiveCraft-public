package dev.aivillages.core.kernel.interaction;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.interaction.contract.InteractionWire;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.production.planning.PlanningModel;
import dev.aivillages.core.kernel.runtime.activity.ActivityRuntime;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;

/** Original A Job correlation for C's bounded, untrusted re-observation proposal. */
public final class AssistanceRuntimeAdapter {
    private AssistanceRuntimeAdapter() {}

    public record Source(UUID storage, long generation, String topology) {
        public Source {
            Objects.requireNonNull(storage);
            BlockerProjection.bounded(generation, 1);
            requireDigest(topology);
        }
    }

    public record Wait(Source source, PlanningExplanationAdapter.ItemDescriptor item, long minimumStock,
                       String inventoryRevision, DialogueSnapshot dialogue) {
        public Wait {
            Objects.requireNonNull(source);
            Objects.requireNonNull(item);
            Objects.requireNonNull(dialogue);
            requireDigest(inventoryRevision);
            if (minimumStock < 1 || minimumStock > 27L * 64
                    || !dialogue.audience().player().equals(dialogue.activity().principal())
                    || dialogue.phase() != DialogueSnapshot.Phase.AWAITING_REPLY && dialogue.phase() != DialogueSnapshot.Phase.CLOSED)
                throw new IllegalArgumentException("Bounded original assistance state");
        }
        public boolean waiting() { return !dialogue.terminal(); }
        Wait observe(DialogueSnapshot state, String inventory) {
            return new Wait(source, item, minimumStock, inventory, state);
        }
    }

    public static final class Check {
        private final Jobs.Guard original;
        private final Wait wait;
        private final DialogueSnapshot pending;
        private final DialogueTransition.Reobserve reobserve;
        private Check(Jobs.Job root, DialogueSnapshot pending, DialogueTransition.Reobserve reobserve) {
            this.original = root.guard();
            this.wait = root.assistance();
            this.pending = pending;
            this.reobserve = reobserve;
        }
    }

    public static final class Review {
        private final Check check;
        private final Wait next;
        private final ActivityRuntime.Proposal proposal;
        private Review(Check check, Wait next, ActivityRuntime.Proposal proposal) {
            this.check = check;
            this.next = next;
            this.proposal = proposal;
        }
        public Wait next() { return next; }
        public boolean resumes() { return proposal != null; }
    }

    public static Wait open(Jobs.Job root, PlanningModel.Snapshot frame, Source source, long capacity, long travel,
                            String inventory, long tick, Map<RecipeChoice.ItemKey, PlanningExplanationAdapter.ItemDescriptor> items) {
        if (!idle(root) || root.assistance() != null || !frameMatches(root, frame)
                || frame.nowMillis() >= root.allowance().deadlineEpochMillis()) return null;
        var ref = reference(root, root.current() == null ? UUID.randomUUID() : root.current().id(),
                Math.max(1, root.generation()), root.revision() + 1);
        var origin = frame.owner();
        var owner = new PlanningModel.Owner(origin.originalOwner(), origin.executor(), ref.generation(), origin.canPropose(),
                origin.unsettledOrUncertain(), origin.cancellationRequested(), origin.retryRequired());
        var projection = new PlanningModel.Snapshot(frame.schema(), frame.world(), frame.root(), ref.revision(), frame.context(),
                owner, frame.goal(), frame.activeDestination(), frame.confirmedCredit(), frame.budget(), frame.nowMillis(), tick,
                frame.stock(), frame.acquisition(), frame.recipes(), frame.facility(), frame.choices(), frame.supportedKinds(),
                frame.progress(), frame.catalogueComplete(), frame.modelAvailable(), frame.returnsUsed(), frame.approach());
        var view = new PlanningExplanationAdapter().exactTrial(projection, root.activity().production().memory(),
                items, root.request().observation());
        var target = new AssistanceFeasibility.Target(ref.world(), ref.principal(), source.storage(),
                frame.goal().policy().staging(), true, true, true, capacity, travel);
        var evidence = evidence(ref, tick);
        var result = new AssistanceFeasibility().assess(ref, r -> r.equals(ref) ? Optional.of(evidence) : Optional.empty(),
                view, target, new AssistanceFeasibility.Question(UUID.randomUUID(), 1, frame.nowMillis(), tick,
                        AssistanceFeasibility.MAX_WAIT_MILLIS));
        if (result.request() == null) return null;
        var requirements = (List<?>) result.blocker().wire().body().get("requirements");
        if (requirements.size() != 1) return null;
        var material = DialogueSnapshot.object(requirements.getFirst());
        var exact = items.values().stream().filter(x -> x.value().equals(material.get("item"))).findFirst().orElseThrow();
        var audience = new DialogueSnapshot.Audience(ref.principal(), UUID.randomUUID());
        var initial = DialogueSnapshot.initial(result.request(), audience);
        var c = dialogue(ref);
        var state = delivered(c, c.begin(initial, actor(initial), frame.nowMillis()).snapshot(), frame.nowMillis());
        return new Wait(source, exact, stock(frame, exact) + (Long) material.get("missing"), inventory, state);
    }

    public static boolean canInstall(Jobs.Job root, Wait wait, long now) {
        if (!idle(root) || root.assistance() != null || wait.dialogue().needsOwnerRevalidation()
                || !wait.waiting() || now >= wait.dialogue().expiresMillis()) return false;
        var ref = wait.dialogue().activity();
        return ref.equals(reference(root, ref.attempt(), Math.max(1, root.generation()), root.revision() + 1))
                && (root.current() == null || root.current().id().equals(ref.attempt()));
    }

    public static boolean current(Jobs.Job root, Wait wait) {
        if (root == null || wait == null) return false;
        var ref = wait.dialogue().activity();
        return ref.revision() <= root.revision() && ref.generation() <= root.generation()
                && (root.state().terminal() || !wait.waiting() || ref.generation() == root.generation())
                && ref.equals(reference(root, ref.attempt(), ref.generation(), ref.revision()));
    }

    public static boolean addressed(Jobs.Job root, TrustedContext caller, UUID question, long revision, long now) {
        if (!idle(root) || !root.origin().equals(caller)) return false;
        var wait = root.assistance();
        return wait != null && wait.waiting() && !wait.dialogue().needsOwnerRevalidation() && current(root, wait)
                && wait.dialogue().questionId().equals(question) && wait.dialogue().dialogueRevision() == revision
                && now >= wait.dialogue().clockMillis() && now < wait.dialogue().expiresMillis();
    }

    public static Check request(Jobs.Job root, TrustedContext caller, UUID question, long revision,
                                long now, long tick, String inventory) {
        if (!addressed(root, caller, question, revision, now)) return null;
        var state = root.assistance().dialogue();
        var c = dialogue(state.activity());
        if (state.waitingRelevantChange() && !root.assistance().inventoryRevision().equals(inventory))
            state = c.relevantChange(state, actor(state), state.activity(), tick, now).snapshot();
        Map<String,Object> body = new LinkedHashMap<>(Map.of("question_id", question.toString(),
                "dialogue_revision", revision, "reply", "CHECK_AGAIN", "text", "done"));
        body.put("selection", null);
        var event = UUID.nameUUIDFromBytes((question + ":" + revision + ":CHECK_AGAIN").getBytes(StandardCharsets.US_ASCII));
        var reply = c.reply(state, actor(state), event, state.activity(), state.responseGeneration(),
                AssistanceDialogue.wire("PlayerReplyIntent", body), now);
        if (reply.proposals().size() != 1 || !(reply.proposals().getFirst() instanceof DialogueTransition.Reobserve reobserve))
            return null;
        return new Check(root, reply.snapshot(), reobserve);
    }

    public static Review review(Jobs.Job root, Check check, Source source, PlanningModel.Snapshot frame,
                                long tick, String inventory, ActivityRuntime.Proposal proposal) {
        if (!correlated(root, check) || !check.wait.source().equals(source) || !frameMatches(root, frame)
                || tick < check.pending.observedWorldRevision() || frame.nowMillis() >= check.pending.expiresMillis()) return null;
        long missing = Math.max(0, check.wait.minimumStock() - stock(frame, check.wait.item()));
        boolean feasible = missing == 0 && proposal != null && proposal.choice() != null && frame.owner().canPropose();
        var ref = check.pending.activity();
        var e = evidence(ref, tick);
        BlockerProjection.Projection blocker = feasible ? null : missing > 0 && missing <= 64 && frame.owner().canPropose()
                ? BlockerProjection.material(e, List.of(Map.of("item", check.wait.item().value(), "missing", missing)), source.storage())
                : BlockerProjection.failure(e, BlockerProjection.Code.DEPENDENCY_NOT_QUALIFIED, "A_RUNTIME");
        var c = dialogue(ref);
        var next = c.observation(check.pending, actor(check.pending), check.reobserve.request(), ref,
                check.pending.questionId(), check.pending.dialogueRevision(), e.evidenceId(), tick,
                new AssistanceFeasibility.Result(feasible, blocker, null, 0), frame.nowMillis()).snapshot();
        if (feasible) {
            if (next.phase() != DialogueSnapshot.Phase.WAITING_OWNER_DECISION) return null;
            next = c.ownerDecision(next, actor(next), next.pendingOwnerRequest(), ref, true, frame.nowMillis()).snapshot();
        } else {
            if (next.phase() != DialogueSnapshot.Phase.AWAITING_REPLY) return null;
            next = delivered(c, next, frame.nowMillis());
        }
        return new Review(check, check.wait.observe(next, inventory), feasible ? proposal : null);
    }

    public static boolean allows(Jobs.Job root, Review review, ActivityRuntime.Proposal proposal, Budgets.Limits remaining, long now) {
        if (review == null || !correlated(root, review.check) || now >= review.next.dialogue().expiresMillis()
                || !Objects.equals(review.proposal, proposal)) return false;
        if (proposal == null) return review.next.waiting();
        return !review.next.waiting() && proposal.root().equals(root.id()) && proposal.expected().equals(root.guard())
                && proposal.allowance().deadlineEpochMillis() == root.allowance().deadlineEpochMillis()
                && remaining.deadlineEpochMillis() == root.allowance().deadlineEpochMillis()
                && proposal.allowance().maxima().entrySet().stream().allMatch(e -> e.getValue() <= remaining.maximum(e.getKey()));
    }

    public static Wait restore(Jobs.Job root, Source source, long now) {
        if (!idle(root)) return null;
        var wait = root.assistance();
        if (!current(root, wait) || !wait.source().equals(source) || !wait.dialogue().needsOwnerRevalidation()) return null;
        var state = wait.dialogue();
        var next = dialogue(state.activity()).revalidateRestored(state, actor(state), state.activity(), state.questionId(),
                state.dialogueRevision(), state.digest(), true, now).snapshot();
        return next.phase() == DialogueSnapshot.Phase.AWAITING_REPLY && !next.needsOwnerRevalidation()
                ? wait.observe(next, wait.inventoryRevision()) : null;
    }

    private static boolean correlated(Jobs.Job root, Check check) {
        if (check == null || !idle(root) || root.assistance() != check.wait || !root.guard().equals(check.original)
                || !current(root, check.wait)) return false;
        var original = check.wait.dialogue();
        var signal = check.reobserve.signal();
        var fields = signal.body();
        var blocker = DialogueSnapshot.object(original.question().body().get("blocker"));
        return signal.kind() == InteractionWire.Kind.ActivityResumeSignal && "REVALIDATE_ONLY".equals(fields.get("request_kind"))
                && original.activity().value().equals(fields.get("activity"))
                && original.questionId().toString().equals(fields.get("question_id"))
                && Objects.equals(original.dialogueRevision(), fields.get("dialogue_revision"))
                && Objects.equals(original.observedWorldRevision(), fields.get("observed_world_revision"))
                && List.of(blocker.get("evidence_id")).equals(fields.get("observations"))
                && check.pending.responseGeneration() == original.responseGeneration() + 1
                && check.reobserve.request().equals(check.pending.pendingObservation());
    }

    private static boolean idle(Jobs.Job root) {
        return root != null && root.state() == Jobs.State.WAITING && root.parent() == null && root.children().isEmpty()
                && root.dependencies().isEmpty() && root.cancellationOutcome() == null && root.activity() != null
                && root.activity().production() != null && root.activity().current() == null
                && (root.current() == null || !root.current().open() && !root.current().uncertain());
    }
    private static boolean frameMatches(Jobs.Job root, PlanningModel.Snapshot f) {
        return root.id().equals(f.root()) && root.origin().scope().worldId().equals(f.world()) && root.origin().equals(f.context())
                && root.revision() == f.revision() && f.owner().originalOwner().equals(root.origin().principal().id())
                && f.owner().executor().equals(root.responsible()) && f.owner().executionGeneration() == root.generation()
                && f.confirmedCredit() == root.fulfilled() && ProductionActivityPlanner.budget(root).equals(f.budget());
    }
    private static long stock(PlanningModel.Snapshot f, PlanningExplanationAdapter.ItemDescriptor item) {
        return f.stock().stream().filter(s -> f.goal().policy().staging().equals(s.location().container())
                && s.item().id().equals(item.registryId()) && s.item().componentDigest().equals(item.componentFingerprint())
                && s.availability() == PlanningModel.Availability.PRESENT && s.permitted()).mapToLong(PlanningModel.Stock::observedUnits).sum();
    }
    private static BlockerProjection.ActivityRef reference(Jobs.Job root, UUID attempt, long generation, long revision) {
        var caller = root.origin();
        return new BlockerProjection.ActivityRef(caller.scope().worldId(), caller.scope().domainId(), caller.principal().id(),
                root.id(), caller.principal().id(), attempt, root.responsible().citizenId(), generation, revision,
                ProductionActivityPlanner.budget(root).initialDigest(), root.allowance().deadlineEpochMillis());
    }
    private static BlockerProjection.Evidence evidence(BlockerProjection.ActivityRef ref, long tick) {
        return new BlockerProjection.Evidence(ref, UUID.randomUUID(), tick, tick, true, true, true, List.of());
    }
    private static DialogueSnapshot delivered(AssistanceDialogue c, DialogueSnapshot state, long now) {
        if (state.pendingPrompt() == null) return state;
        var message = state.pendingPrompt();
        var ready = c.modelReady(state, actor(state), message, state.responseGeneration(), now).snapshot();
        return c.delivered(ready, actor(state), message, ready.responseGeneration(), now).snapshot();
    }
    private static AssistanceDialogue dialogue(BlockerProjection.ActivityRef ref) {
        return new AssistanceDialogue((origin, original, question, revision, audience, actor) -> original.equals(ref));
    }
    private static AssistanceDialogue.Actor actor(DialogueSnapshot state) {
        var ref = state.activity();
        return new AssistanceDialogue.Actor(ref.world(), ref.domain(), ref.principal(), ref.citizen(),
                state.audience().player(), state.audience().session());
    }
    private static void requireDigest(String value) {
        if (value == null || !value.matches("[0-9a-f]{64}")) throw new IllegalArgumentException("Exact evidence digest");
    }
}
