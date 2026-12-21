package dev.aivillages.core.kernel;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Jobs.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static org.junit.jupiter.api.Assertions.*;

class LogisticsRuntimeAdapterTest {
    private static final Clock CLOCK = Clock.fixed(Instant.ofEpochMilli(1000), ZoneOffset.UTC);
    private static final Budgets.Limits ONE_EFFECT = new Budgets.Limits(Map.of(
            Budgets.Kind.ATTEMPTED_EFFECTS, 1L, Budgets.Kind.COMMITTED_EFFECTS, 1L), 10_000);

    private static final class Owner {
        final TrustedContext origin = JobLifecycleStoreTest.owner(UUID.randomUUID());
        final ActorRef actor = JobLifecycleStoreTest.actor();
        final ObservationRef seen = JobLifecycleStoreTest.observation();
        final CapabilityRequest request = new LogisticsInvocation(LogisticsInvocation.Mode.FOLLOW, 1, 90,
                null, null, null, null, 0, null, null).request(actor, 1);
        boolean controls = true;
        final JobLifecycleStore jobs = new JobLifecycleStore(new Snapshot(origin.scope().worldId(), 0, List.of(), List.of()),
                (expected, next) -> CompletableFuture.completedFuture(next),
                JobLifecycleStore.privateJobs((actor, caller) -> controls && origin.equals(caller)), stop -> {},
                LogisticsInvocation.catalog(PlanningGoals.catalog()), JobLifecycleStoreTest.environment(), CLOCK, Settings.defaults(), false);
        String saved;
        final LogisticsRuntimeAdapter runtime = new LogisticsRuntimeAdapter(jobs, CLOCK, ignored -> saved);

        LogisticsRuntimeAdapter.AttemptOwner assign() {
            return assign(request);
        }

        LogisticsRuntimeAdapter.AttemptOwner assign(CapabilityRequest request) {
            var accepted = runtime.submit(UUID.randomUUID(), request, origin, seen, ONE_EFFECT);
            assertTrue(accepted.accepted(), accepted.toString());
            jobs.tick();
            assertTrue(runtime.assign(jobs.query(accepted.job().id(), origin)).accepted());
            jobs.tick();
            return runtime.open(jobs.query(accepted.job().id(), origin));
        }
    }

    @Test void onlyTheSubmittingPrincipalCanSeeAnUnacknowledgedAdmission() {
        var f = new Owner();
        var proposal = UUID.randomUUID();
        var submitted = f.runtime.submit(proposal, f.request, f.origin, f.seen, ONE_EFFECT);
        assertEquals(Code.PENDING, submitted.code());
        var id = submitted.job().id();
        assertTrue(f.jobs.logisticsAdmissionPending(id, f.origin));
        assertFalse(f.jobs.logisticsAdmissionPending(proposal, f.origin));
        assertFalse(f.jobs.logisticsAdmissionPending(id, JobLifecycleStoreTest.owner(f.origin.scope().worldId())));
        assertFalse(f.jobs.logisticsAdmissionPending(id, JobLifecycleStoreTest.owner(UUID.randomUUID())));
        assertThrows(SecurityException.class, () -> f.jobs.query(id, f.origin));
        assertFalse(f.jobs.mayControl(id, 0, f.origin));
        assertTrue(f.jobs.bySubmission(proposal, f.origin).isEmpty());
        f.jobs.tick();
        assertFalse(f.jobs.logisticsAdmissionPending(id, f.origin));
        var ready = f.jobs.query(id, f.origin);
        assertEquals(State.READY, ready.state());
        assertTrue(f.runtime.assign(ready).accepted());
        assertFalse(f.jobs.logisticsAdmissionPending(id, f.origin));
        assertEquals(ready, f.jobs.query(id, f.origin));
    }

    @Test void aFailedPublicationAndOtherJobTypesAreNotPendingLogistics() {
        var f = new Owner();
        var memory = new JobLifecycleStoreTest.Memory(f.origin.scope().worldId());
        memory.hold = true;
        var jobs = new JobLifecycleStore(memory.state, memory,
                JobLifecycleStore.privateJobs((actor, caller) -> f.origin.equals(caller)), stop -> {},
                LogisticsInvocation.catalog(PlanningGoals.catalog()), JobLifecycleStoreTest.environment(), CLOCK,
                Settings.defaults(), false);
        var runtime = new LogisticsRuntimeAdapter(jobs, CLOCK);
        var id = runtime.submit(UUID.randomUUID(), f.request, f.origin, f.seen, ONE_EFFECT).job().id();
        jobs.tick();
        assertTrue(jobs.logisticsAdmissionPending(id, f.origin));
        memory.held.completeExceptionally(new IllegalStateException("failed publication"));
        jobs.tick();
        assertFalse(jobs.logisticsAdmissionPending(id, f.origin));
        assertThrows(SecurityException.class, () -> jobs.query(id, f.origin));

        var other = new JobLifecycleStoreTest.Scene();
        other.memory.hold = true;
        var crop = other.store.create(id, id, JobLifecycleStoreTest.request(other.actor, 1), other.owner,
                f.seen, JobLifecycleStoreTest.limits(11_000), List.of());
        assertEquals(Code.PENDING, crop.code());
        assertFalse(other.store.logisticsAdmissionPending(id, other.owner));
    }

    @Test void savedSettlementCreditsTheOriginalJobAfterAcknowledgementOnce() {
        var f = new Owner();
        var request = new LogisticsInvocation(LogisticsInvocation.Mode.TRANSFER_EXISTING, 1, 90, null,
                new LogisticsInvocation.Endpoint(UUID.randomUUID(), 1),
                new LogisticsInvocation.Endpoint(UUID.randomUUID(), 1), null, 0, "minecraft:oak_log",
                "a".repeat(64)).request(f.actor, 4);
        var attempt = f.assign(request);
        attempt.begin(attempt.operation(), () -> true).settle(true);
        assertTrue(attempt.publish(ExecutionStatus.SUCCEEDED, null,
                LogisticsRuntimeAdapter.awaitingSaves("b".repeat(64))).accepted());
        f.jobs.tick();
        var live = f.jobs.query(attempt.original().id(), f.origin);
        assertTrue(LogisticsRuntimeAdapter.needsSavedSettlement(live));
        assertEquals(0, live.fulfilled());
        assertFalse(f.runtime.settleSaved(live).accepted());
        f.saved = "c".repeat(64);
        assertEquals(Code.CONFLICT, f.jobs.settleLogistics(live.id(),
                new Guard(live.revision() - 1, live.generation()), f.origin).code());
        assertEquals(Code.PENDING, f.runtime.settleSaved(live).code());
        assertEquals(0, f.jobs.query(live.id(), f.origin).fulfilled());
        f.jobs.tick();
        var settled = f.jobs.query(live.id(), f.origin);
        assertEquals(4, settled.fulfilled());
        assertEquals(live.current().id(), settled.current().id());
        assertEquals(live.generation(), settled.generation());
        assertEquals(live.allowance(), settled.allowance());
        assertEquals(live.usage(), settled.usage());
        assertEquals(live.current().effects(), settled.current().effects());
        assertEquals(Code.DUPLICATE, f.runtime.settleSaved(settled).code());
        assertEquals(settled, f.jobs.query(settled.id(), f.origin));
    }

    @Test void statusBetweenSettlementWriteAndNextTickRequiresTheExactAcknowledgement() {
        var f = new Owner();
        var request = new LogisticsInvocation(LogisticsInvocation.Mode.TRANSFER_EXISTING, 1, 90, null,
                new LogisticsInvocation.Endpoint(UUID.randomUUID(), 1),
                new LogisticsInvocation.Endpoint(UUID.randomUUID(), 1), null, 0, "minecraft:oak_log",
                "a".repeat(64)).request(f.actor, 4);
        var attempt = f.assign(request);
        attempt.begin(attempt.operation(), () -> true).settle(true);
        assertTrue(attempt.publish(ExecutionStatus.SUCCEEDED, null,
                LogisticsRuntimeAdapter.awaitingSaves("b".repeat(64))).accepted());
        f.jobs.tick();
        var saved = f.jobs.snapshot();
        var root = attempt.original().id();
        var stranger = JobLifecycleStoreTest.owner(saved.worldId());
        for (boolean fail : new boolean[]{true, false}) {
            var memory = new JobLifecycleStoreTest.Memory(saved.worldId());
            memory.state = saved;
            memory.hold = true;
            var jobs = new JobLifecycleStore(saved, memory,
                    JobLifecycleStore.privateJobs((actor, caller) -> f.origin.equals(caller)), stop -> {},
                    LogisticsInvocation.catalog(PlanningGoals.catalog()), JobLifecycleStoreTest.environment(),
                    CLOCK, Settings.defaults(), false);
            var runtime = new LogisticsRuntimeAdapter(jobs, CLOCK, ignored -> "c".repeat(64));
            var live = jobs.query(root, f.origin);
            assertEquals(Code.PENDING, runtime.settleSaved(live).code());
            assertEquals(0, jobs.logisticsStatus(root, f.origin).fulfilled());
            if (fail) memory.held.completeExceptionally(new IllegalStateException("failed settlement"));
            else memory.release();
            assertThrows(SecurityException.class, () -> jobs.logisticsStatus(root, stranger));
            assertSame(saved, jobs.snapshot());
            var status = jobs.logisticsStatus(root, f.origin);
            assertEquals(fail ? 0 : 4, status.fulfilled());
            assertEquals(!fail, LogisticsRuntimeAdapter.savedSettlement(status, status.current()));
            assertEquals(live.current().id(), status.current().id());
            assertEquals(live.usage(), status.usage());
            jobs.tick();
            assertEquals(status, jobs.query(root, f.origin));
            assertEquals(1, memory.writes);
        }
    }

    @Test void duplicateMapsOnceAndOnePermitCanReachNative() {
        var f = new Owner();
        var proposal = UUID.randomUUID();
        var first = f.runtime.submit(proposal, f.request, f.origin, f.seen, ONE_EFFECT);
        var duplicatePending = f.runtime.submit(proposal, f.request, f.origin, f.seen, ONE_EFFECT);
        assertTrue(first.accepted(), first.toString());
        assertEquals(first.job().id(), duplicatePending.job().id());
        f.jobs.tick();
        var duplicate = f.runtime.submit(proposal, f.request, f.origin, f.seen, ONE_EFFECT);
        assertEquals(Code.DUPLICATE, duplicate.code());
        assertEquals(first.job().id(), duplicate.job().id());
        assertEquals(1, f.jobs.snapshot().jobs().size());

        assertTrue(f.runtime.assign(duplicate.job()).accepted());
        f.jobs.tick();
        var original = f.jobs.query(first.job().id(), f.origin);
        var owner = f.runtime.open(original);
        assertSame(owner, f.runtime.open(original));
        var operation = owner.operation();
        var calls = new AtomicInteger();
        var permit = owner.begin(operation, () -> { calls.incrementAndGet(); return true; });
        assertNotNull(permit);
        permit.settle(true);
        assertNull(owner.begin(operation, () -> { calls.incrementAndGet(); return true; }));
        assertEquals(1, calls.get());
        assertTrue(owner.publish(ExecutionStatus.SUCCEEDED, null, "observed-finite-follow").accepted());
        f.jobs.tick();
        var complete = f.jobs.query(first.job().id(), f.origin);
        assertEquals(State.SUCCEEDED, complete.state());
        assertEquals(0, complete.fulfilled());
        assertEquals(1, complete.current().effects());
    }

    @Test void staleOwnerExpiredAllowanceAndDeniedGrantNeverReachASecondNativeEffect() {
        var f = new Owner();
        var owner = f.assign();
        var operation = owner.operation();
        assertNull(owner.begin(UUID.randomUUID(), () -> fail("Stale operation reached the native grant")));
        assertNull(owner.begin(operation, () -> false));
        assertEquals(operation, owner.operation());
        f.controls = false;
        assertNull(owner.begin(operation, () -> fail("Revoked owner reached the native grant")));
        f.controls = true;
        owner.begin(operation, () -> true).settle(true);
        assertThrows(Budgets.Exhausted.class, () -> owner.begin(owner.operation(), () -> fail("Exhausted budget reached the grant")));
        var job = f.jobs.query(owner.original().id(), f.origin);
        assertTrue(f.jobs.cancel(job.id(), job.guard(), f.origin).accepted());
        assertNull(owner.begin(owner.operation(), () -> fail("Pending cancellation reached the native grant")));
        assertEquals(1L, owner.usage().snapshot().get(Budgets.Kind.COMMITTED_EFFECTS));
        f.jobs.tick();
        assertFalse(owner.current());
    }

    @Test void cancellationBeforeTheNativeRunOpensClosesTheAssignedAttemptWithoutEffects() {
        var f = new Owner();
        var accepted = f.runtime.submit(UUID.randomUUID(), f.request, f.origin, f.seen, ONE_EFFECT);
        f.jobs.tick();
        assertTrue(f.runtime.assign(f.jobs.query(accepted.job().id(), f.origin)).accepted());
        f.jobs.tick();
        var assigned = f.jobs.query(accepted.job().id(), f.origin);
        assertFalse(f.runtime.closeUnopened(assigned).accepted(), "An active assignment is not closed");
        assertTrue(f.jobs.cancel(assigned.id(), assigned.guard(), f.origin).accepted());
        f.jobs.tick();
        var cancelling = f.jobs.query(assigned.id(), f.origin);
        assertEquals(State.CANCELLING, cancelling.state());
        assertThrows(IllegalStateException.class, () -> f.runtime.open(cancelling));

        assertTrue(f.runtime.closeUnopened(cancelling).accepted());
        f.jobs.tick();
        var closed = f.jobs.query(assigned.id(), f.origin);
        assertEquals(State.CANCELLED, closed.state());
        assertEquals(0, closed.current().effects());
        assertEquals(0, closed.current().credited());
    }

    @Test void onlyExplicitStoredVersionAndPrivateNativeCompilerCanUseTheBinding() {
        var f = new Owner();
        var encoded = RequestCodec.encode(f.request);
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decode(encoded));
        assertEquals(f.request, assertInstanceOf(RequestCodec.Valid.class, RequestCodec.decodeStored(encoded)).request());
        var unknown = encoded.replace("\"version\":1", "\"version\":2");
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decodeStored(unknown));
        var methods = LogisticsRuntimeAdapter.compileMethods();
        assertEquals(4, methods.size());
        for (var entry : methods.entrySet()) {
            var signature = GatewayPrimitives.logistics(entry.getKey());
            assertTrue(GatewayPrimitives.instance().find(signature.id(), signature.version()).isEmpty());
            assertEquals(entry.getKey().spec().id(), entry.getValue().capability());
        }
    }
}
