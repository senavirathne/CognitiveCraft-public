package dev.aivillages.core.kernel;

import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.function.BooleanSupplier;
import org.junit.jupiter.api.Test;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.OakPlankTestSupport.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static dev.aivillages.core.kernel.ProcedureTest.RELAY;
import static dev.aivillages.core.kernel.ResourceLeases.*;
import static org.junit.jupiter.api.Assertions.*;

/** Real interpreter, lease service, job ownership and gateway. Only native inventory and disk are simulated. */
final class ProcedureLeaseTest {
    private static final class Stores extends OakPlankTestSupport.World {
        int heldSticks, output, revision;
        boolean swapOnApproach;
        boolean second;
        Stores() { logs = 1; }
        @Override String custody() { return RecipeTransaction.fingerprint(actorLogs + "/" + actorPlanks + "/" + heldSticks); }
        @Override public RecipeTransaction.Preflight recipePreflight(ValidatedRequest request) {
            second = request.request().capability().equals(StickProduction.ID);
            var current = second ? new RecipeTransaction.Snapshot(RecipeProduction.of(StickProduction.ID).recipe(),
                    RecipeTransaction.fingerprint("second"), 1, 2, 4, 0) : recipe;
            return new RecipeTransaction.Preflight(ObservationStatus.PRESENT, current, second ? chestPlanks : logs,
                    64, second ? "relay" : "source", second ? "target" : "relay", sourceHash(), custody(), 27, 27, null);
        }
        @Override public BooleanSupplier watchIntermediate(ContainerRef target) {
            assertEquals(RELAY, target);
            int captured = revision;
            return () -> revision == captured;
        }
        @Override public SurvivalGateway.Movement moveRecipe(ActorRef actor, SurvivalGateway.Cell target, int maximum) {
            if (swapOnApproach && second) revision++;
            return super.move(actor, target, maximum);
        }
        @Override public RecipeTransaction.Mutation withdrawRecipeInput(ActorRef actor, ContainerRef from,
                        RecipeTransaction.Preflight preflight, String expected, String source) {
            if (!second) return super.withdrawRecipeInput(actor, from, preflight, expected, source);
            assertEquals(RELAY, from);
            assertEquals(4, chestPlanks);
            assertEquals(custody(), expected);
            chestPlanks -= 2;
            actorPlanks += 2;
            withdrawals++;
            return new RecipeTransaction.Mutation(0, 0, 2, 0, expected, custody(), sourceHash(), null);
        }
        @Override public RecipeTransaction.Mutation craftRecipe(ActorRef actor, RecipeTransaction.Preflight preflight,
                                                                String expected) {
            if (!second) return super.craftRecipe(actor, preflight, expected);
            assertEquals(2, actorPlanks);
            assertEquals(custody(), expected);
            actorPlanks -= 2;
            heldSticks += 4;
            crafts++;
            return new RecipeTransaction.Mutation(2, 4, 0, 0, expected, custody(), "", null);
        }
        @Override public RecipeTransaction.Mutation depositRecipeOutput(ActorRef actor, ContainerRef to,
                        RecipeTransaction.Preflight preflight, String expected, int amount) {
            if (!second) return super.depositRecipeOutput(actor, to, preflight, expected, amount);
            assertEquals(TARGET, to);
            assertEquals(4, heldSticks);
            assertEquals(custody(), expected);
            heldSticks -= amount;
            output += amount;
            deposits++;
            return new RecipeTransaction.Mutation(0, 0, amount, 0, expected, custody(), "", null);
        }
    }

    private final Stores world = new Stores();
    private BoundedSkillExecutor.Summary execute() {
        var fixture = new ProcedureTest();
        var jobs = fixture.reopen();
        var job = fixture.assign(jobs);
        var owners = new JobLeaseOwners(jobs, CLOCK);
        var leases = new ResourceLeaseService(Snapshot.empty(OWNER.scope().worldId()),
                (old, next) -> CompletableFuture.completedFuture(next), owners,
                (resource, owner) -> new Observation(resource, ObservationStatus.PRESENT,
                        resource.kind() == ResourceLeases.Kind.STOCK
                                ? resource.area().equals(ResourceLeases.point(SOURCE)) ? world.logs : world.chestPlanks : 1,
                        resource.area().toString(), world.tick, 1, null), Settings.production(), () -> world.tick, CLOCK, false);
        leases.tick();
        var raw = new SurvivalGateway(world, (a,e,c) -> a.equals(ACTOR) && c.equals(OWNER),
                new SurvivalGateway.Limits(8, 512, 64, 16, 256, 1, 200, 32), CLOCK);
        var gateway = new LeasedGateway(raw, leases, (request, run) -> LeasedGateway.workspaces(owners, request, run),
                () -> world.tick, 1200, 200, 64, 512);
        var executor = new BoundedSkillExecutor(fixture.artifacts(), PlanningGoals.catalog(), GatewayPrimitives.instance(),
                (a,r,c) -> true, (permit,request,limits) -> false, new BoundedSkillExecutor.ControlPolicy() {
                    public boolean mayInspect(TrustedContext c, TrustedContext o, UUID id) { return c.equals(o); }
                    public boolean mayCancel(TrustedContext c, TrustedContext o, UUID id) { return c.equals(o); }
                }, gateway, gateway::releaseRun, CLOCK, () -> world.tick, new BoundedSkillExecutor.Settings(8,16,32,64));
        var attempt = job.current();
        var ref = attempt.executions().getFirst();
        var start = executor.startAdmitted(attempt.bound(), ref.artifact(), new RunCorrelation(ref.runId(), ref.artifact(), null),
                OakPlankProduction.executionLimits(CLOCK.millis()), new Budgets.Ledger(job.allowance(), CLOCK));
        var run = assertInstanceOf(BoundedSkillExecutor.Started.class, start).run();
        for (int n = 0; n < 220; n++) {
            world.tick++;
            raw.tick();
            leases.tick();
            gateway.tick();
            var result = run.tick(OWNER);
            if (result.phase() == BoundedSkillExecutor.Phase.TERMINAL) {
                assertNull(world.held);
                var summary = result.summary();
                assertEquals(ref.runId(), summary.runId());
                assertEquals(Set.copyOf(ref.pinned()), Set.copyOf(summary.pinned()));
                assertTrue(summary.resourceReceipts().stream().allMatch(r -> ref.runId().equals(r.runId())));
                return summary;
            }
        }
        throw new AssertionError("Lease handoff stalled");
    }
    @Test void acknowledgedReleaseAndReacquisitionConserveOneRootAndBothAmounts() {
        var result = execute();
        assertEquals(ExecutionStatus.SUCCEEDED, result.outcome().status(), result.outcome().toString());
        assertEquals(6, result.committedEffects());
        assertEquals(6, result.resourceReceipts().size());
        assertEquals(0, world.logs);
        assertEquals(2, world.chestPlanks);
        assertEquals(4, world.output);
        assertEquals(0, world.actorLogs + world.actorPlanks + world.heldSticks);
        assertEquals(2, world.withdrawals);
    }
    @Test void prefilledRelayCannotSilentlySupplyTheSecondBatch() {
        world.chestPlanks = 1;
        var result = execute();
        assertEquals(Reason.STALE_OBSERVATION, result.outcome().reason());
        assertEquals(3, result.committedEffects());
        assertEquals(5, world.chestPlanks);
        assertEquals(0, world.output);
    }
    @Test void identicalReplacementAfterPreflightCannotAuthorizeASecondWithdrawal() {
        world.swapOnApproach = true;
        var result = execute();
        assertEquals(Reason.STALE_OBSERVATION, result.outcome().reason(), result.outcome().toString());
        assertEquals(3, result.committedEffects());
        assertEquals(4, world.chestPlanks);
        assertEquals(0, world.output);
        assertEquals(1, world.withdrawals);
    }
}
