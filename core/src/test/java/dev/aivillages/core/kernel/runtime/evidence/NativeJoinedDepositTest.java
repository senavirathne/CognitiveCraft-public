package dev.aivillages.core.kernel.runtime.evidence;

import dev.aivillages.core.kernel.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.runtime.evidence.NativeDeposit.*;
import static org.junit.jupiter.api.Assertions.*;

/** Causal data/store contracts; these synthetic records contribute no native case passes. */
final class NativeJoinedDepositTest {
    static Entry entry() {
        return entry(false);
    }
    static Entry entry(boolean child) {
        var p=NativePickupTest.completed(NativePickupTest.intent(NativePickupTest.harvest(NativePickupTest.LOG,1,child),4),0);
        var h=p.intent().harvest().intent();var key=p.intent().key();
        var actor=p.result().actor();var empty=Collections.nCopies(27,new Slot("minecraft:air",0));
        var chest=new Participant(Kind.CHEST,actor.dimension(),"10,64,10",UUID.randomUUID(),5,empty);
        var old=p.intent().conditions();var conditions=new Conditions(old.citizen(),old.jobRevision()+1,old.deadlineEpochMillis(),15_000,old.effectsRemaining()-1,40,2500,1000,old.claims(),p.result().usage());
        var trail=p.intent().actorTrail();var arrival=new NativePickup.Trail(trail.entity(),trail.incarnation(),trail.chunks(),trail.chunks().getFirst());
        var prefix=new NativeJoinedDeposit.Prefix(p,arrival);
        var intent=new Intent(new Key(key.world(),key.root(),key.step(),key.attempt(),key.generation(),3),h.origin(),h.run(),UUID.randomUUID(),
                actor,chest,h.item(),0,0,64,conditions,new ResourceReceiptPrefix(List.of(p.intent().harvest().result().receipt(),p.result().receipt())),prefix);
        var actorSlots=new ArrayList<>(actor.slots());actorSlots.set(0,new Slot("minecraft:air",0));
        var chestSlots=new ArrayList<>(chest.slots());chestSlots.set(0,new Slot(h.item(),1));
        var afterActor=new Participant(actor.kind(),actor.dimension(),actor.address(),actor.incarnation(),actor.revision()+1,actorSlots);
        var afterChest=new Participant(chest.kind(),chest.dimension(),chest.address(),chest.incarnation(),chest.revision()+1,chestSlots);
        var r=p.result().receipt();var receipt=new ResourceDelivery.Receipt(UUID.randomUUID(),r.origin(),r.runId(),intent.operation(),r.batchId(),r.actor(),r.source(),r.destination(),r.item(),
                ResourceDelivery.Stage.DEPOSIT,1,r.sourceBlock(),r.dropIds());
        var usage=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);usage.putAll(p.result().usage());usage.put(Budgets.Kind.ATTEMPTED_EFFECTS,3L);usage.put(Budgets.Kind.COMMITTED_EFFECTS,3L);
        return new Entry(intent,NativeDeposit.observed(intent,afterActor,afterChest,"",receipt,usage));
    }
    private static Jobs.Job interrupted(Entry e, UUID id, long generation, boolean uncertain) {
        var intent = e.intent();
        var key = intent.key();
        var actor = e.result().receipt().actor();
        var request = new Contracts.ValidatedRequest(new Contracts.CapabilityRequest(OakLogDelivery.ID,
                Map.of("actor", new Contracts.ActorValue(actor))), intent.origin(),
                new Contracts.ObservationRef(UUID.randomUUID(), 1, actor.dimension()));
        long deadline = intent.conditions().deadlineEpochMillis();
        var limits = new Budgets.Limits(Map.of(Budgets.Kind.CALLS, 1L), deadline);
        var method = new Contracts.ArtifactRef(OakLogDelivery.ID, "a".repeat(64));
        var ref = new Jobs.ExecutionReference(intent.run(), method, List.of(method));
        var attempt = new Jobs.Attempt(id, generation, actor, request, limits, List.of(ref),
                Map.of(), List.of(), 0, 0, null, uncertain, 0);
        return new Jobs.Job(key.step(), UUID.randomUUID(), 3, request, null, List.of(), List.of(),
                Jobs.State.INTERRUPTED, Outcomes.Reason.INTERRUPTED, null, limits, Map.of(), generation,
                List.of(attempt), List.of());
    }

    @Test void unchangedSettledHarvestCannotFenceItsWorkersNextHarvestDuringEitherWrite() {
        var e = entry();
        var verified = new Entry(e.intent(), e.result(), new Verification(Reconciliation.SAVED_COMPLETE,
                e.result().actor(), e.result().chest(), marker(e), marker(e), UUID.randomUUID(), 100, saved(e)));
        var pickup = e.intent().pickupPrefix().pickup();
        var earlier = pickup.intent().harvest();
        var prior = earlier.intent();
        var world = prior.key().world();
        var job = UUID.randomUUID();
        var key = new Key(world, job, job, UUID.randomUUID(), 1, 1);
        var next = new NativeHarvest.Intent(key, prior.origin(), UUID.randomUUID(), UUID.randomUUID(),
                prior.actor(), prior.area(), prior.destination(), prior.item(), prior.source(), prior.conditions(), prior.actorBefore());
        var clock = new HarvestEvidenceStoreTest.Time();
        var port = new HarvestEvidenceStoreTest.Port(next);
        var harvests = new HarvestEvidenceStore(new HarvestJournal.Snapshot(world, UUID.randomUUID(), 2, List.of(earlier)),
                (a,b) -> CompletableFuture.completedFuture(b), port, clock, 100, false);
        var pickups = new PickupEvidenceStore(new PickupJournal.Snapshot(world, UUID.randomUUID(), 2, List.of(pickup)),
                harvests, (a,b) -> { throw new AssertionError(); }, new PickupEvidenceStoreTest.Port(), clock, 100, false);
        var deposits = new DepositEvidenceStore(new DepositJournal.Snapshot(world, UUID.randomUUID(), 3, List.of(verified)),
                (a,b) -> { throw new AssertionError(); }, new DepositEvidenceStoreTest.Port(), clock, 100, false);
        harvests.attachPickup(pickups);
        pickups.attachDeposit(deposits);
        assertTrue(pickups.settledHarvest(earlier));
        var source = next.source();
        Runnable checkPending = () -> {
            assertTrue(harvests.pending());
            assertTrue(pickups.settledHarvest(earlier));
            assertFalse(harvests.conflicts(next.actor(), source.dimension(), source.x(), source.y(), source.z(), key.token()));
            assertTrue(harvests.conflicts(next.actor(), source.dimension(), source.x(), source.y(), source.z(), ""));
            assertNull(harvests.acknowledged(key));
        };
        assertEquals(HarvestEvidenceStore.Code.PENDING, harvests.prepare(next).code());
        checkPending.run();
        harvests.tick();
        var prepared = harvests.prepare(next).prepared();
        assertEquals(HarvestEvidenceStore.Code.PENDING, harvests.perform(prepared).code());
        checkPending.run();
        harvests.tick();
        assertEquals(HarvestEvidenceStore.Code.RESULT_ACKNOWLEDGED, harvests.perform(prepared).code());
        assertNotNull(harvests.acknowledged(key));
        assertEquals(1, port.calls);
    }

    @Test void restoredPickupNeedsMembershipOnlyUntilVerifiedOrSuperseded() {
        var e = entry();
        var p = e.intent().pickupPrefix().pickup();
        var key = p.intent().key();
        var actor = p.result().receipt().actor().entityId();
        var job = interrupted(e, key.attempt(), key.generation(), true);
        var expected = Map.of(actor, p.intent().conditions().deadlineEpochMillis());
        assertEquals(expected, CitizenOccupation.pendingSettlements(List.of(job), List.of(p), List.of()));
        assertEquals(expected, CitizenOccupation.pendingSettlements(List.of(job),
                List.of(new NativePickup.Entry(p.intent(), null)), List.of()));
        var verified = new NativePickup.Entry(p.intent(), p.result(), new NativePickup.Verification(
                NativePickup.Reconciliation.SAVED_COMPLETE, NativePickupTest.saved(p), UUID.randomUUID(), 100));
        assertTrue(CitizenOccupation.pendingSettlements(List.of(job), List.of(verified), List.of()).isEmpty());
        assertTrue(CitizenOccupation.pendingSettlements(List.of(job), List.of(entry().intent().pickupPrefix().pickup()),
                List.of()).isEmpty());
    }

    @Test void interruptedDepositKeepsOnlyItsOwnUncertainWorkerUntilVerificationOrDeadline() {
        var e = entry();
        var intent = e.intent();
        var key = intent.key();
        var actor = e.result().receipt().actor();
        long deadline = intent.conditions().deadlineEpochMillis();
        var job = interrupted(e, key.attempt(), key.generation(), true);
        assertTrue(CitizenOccupation.entities(List.of(job)).isEmpty());
        var holds = CitizenOccupation.pendingSettlements(List.of(job), List.of(), List.of(e));
        assertEquals(Map.of(actor.entityId(), deadline), holds);
        var verified = new Entry(intent, e.result(), new Verification(Reconciliation.SAVED_COMPLETE,
                e.result().actor(), e.result().chest(), marker(e), marker(e), UUID.randomUUID(), 100, saved(e)));
        assertTrue(CitizenOccupation.pendingSettlements(List.of(job), List.of(intent.pickupPrefix().pickup()), List.of(verified)).isEmpty());
        assertTrue(CitizenOccupation.pendingSettlements(List.of(job), List.of(), List.of()).isEmpty());
        for (var unrelated : List.of(interrupted(e, UUID.randomUUID(), key.generation(), true),
                interrupted(e, key.attempt(), key.generation() + 1, true),
                interrupted(e, key.attempt(), key.generation(), false))) {
            assertTrue(CitizenOccupation.pendingSettlements(List.of(unrelated), List.of(), List.of(e)).isEmpty());
            assertTrue(CitizenOccupation.pendingSettlements(List.of(unrelated),
                    List.of(intent.pickupPrefix().pickup()), List.of()).isEmpty());
        }
    }

    static Marker marker(Entry e){return new Marker(e.token(),e.intent().digest(),MarkerPhase.RESULT,e.result().digest());}
    static NativePickup.Observation saved(Entry e) {
        var prefix=e.intent().pickupPrefix();var p=prefix.pickup();var marker=marker(e);var rows=new ArrayList<NativePickup.MembershipWitness>();
        for(var chunk:prefix.actorTrail().chunks())rows.add(new NativePickup.MembershipWitness(new NativePickup.Member(NativePickup.Role.ACTOR,prefix.actorTrail().entity(),chunk),
                e.result().actor().incarnation(),e.result().actor().revision(),marker,true,chunk.equals(prefix.actorTrail().current()),chunk.equals(prefix.actorTrail().current()),NativeDeposit.sha(chunk.toString())));
        for(var chunk:p.intent().dropTrail().chunks())rows.add(new NativePickup.MembershipWitness(new NativePickup.Member(NativePickup.Role.DROP,p.intent().dropTrail().entity(),chunk),
                p.intent().dropTrail().incarnation(),p.intent().harvest().result().drops().getFirst().revision(),marker,true,false,false,NativeDeposit.sha(chunk.toString())));
        return new NativePickup.Observation(new Witness(e.result().actor(),marker,true),new NativeHarvest.SourceWitness(p.result().source(),marker,true),null,
                new NativePickup.TrailWitness(prefix.actorTrail(),marker,true),new NativePickup.TrailWitness(p.intent().dropTrail(),marker,true),rows);
    }
    static Witness chest(Entry e){return new Witness(e.result().chest(),marker(e),true);}
    @Test void completeOriginalChainRoundTripsWithItsOwnAdditiveSchemaAndThreeCumulativeEffects() {
        var e=entry();var o=saved(e);assertEquals(Reconciliation.SAVED_COMPLETE,classify(e,o.actor(),chest(e),o));
        var verified=new Entry(e.intent(),e.result(),new Verification(Reconciliation.SAVED_COMPLETE,e.result().actor(),e.result().chest(),marker(e),marker(e),UUID.randomUUID(),100,o));
        assertEquals(verified,decode(encode(verified)));assertTrue(new String(encode(verified),java.nio.charset.StandardCharsets.UTF_8).contains("\"schema\":3"));
        assertEquals(3L,e.result().usage().get(Budgets.Kind.COMMITTED_EFFECTS));assertEquals(2,e.intent().receiptPrefix().receipts().size());
    }
    @Test void actorAndChestCountsAloneCannotUpgradeAnOldDepositIntoJoinedProof() {
        var e=entry();assertEquals(Reconciliation.UNPROVEN,classify(e,saved(e).actor(),chest(e)));
        assertEquals(Reconciliation.WAIT_WORLD,classify(e,saved(e).actor(),chest(e),null));
        assertThrows(IllegalArgumentException.class,()->new Entry(e.intent(),e.result(),new Verification(Reconciliation.SAVED_COMPLETE,e.result().actor(),e.result().chest(),marker(e),marker(e),UUID.randomUUID(),100)));
    }
    @Test void missingDepartureFrameAndUnexpectedLiveDropDoNotProveTheOriginalDeposit() {
        var e=entry();var o=saved(e);var missing=NativePickupTest.members(o,o.memberships().subList(1,o.memberships().size()));
        assertEquals(Reconciliation.WAIT_WORLD,classify(e,o.actor(),chest(e),missing));
        var original=e.intent().pickupPrefix().pickup().intent().harvest().result().drops().getFirst();
        var duplicate=new NativePickup.Observation(o.actor(),o.source(),new NativeHarvest.DropWitness(original,marker(e),true),o.actorTrail(),o.dropTrail(),o.memberships());
        assertEquals(Reconciliation.UNPROVEN,classify(e,o.actor(),chest(e),duplicate));
    }
    @Test void returnedAirAtTheOriginalCoordinatesCannotBorrowTheSavedSourceIncarnation() {
        var e=entry();var o=saved(e);var s=o.source().source();
        var replacement=new NativeHarvest.Source(s.dimension(),s.x(),s.y(),s.z(),UUID.randomUUID(),s.revision(),s.state());
        var changed=new NativePickup.Observation(o.actor(),new NativeHarvest.SourceWitness(replacement,marker(e),true),null,o.actorTrail(),o.dropTrail(),o.memberships());
        assertEquals(Reconciliation.UNPROVEN,classify(e,o.actor(),chest(e),changed));
    }
    @Test void oldHarvestOrPickupMarkerCannotStandInForTheJoinedNativeCohort() {
        var e=entry();var o=saved(e);var p=e.intent().pickupPrefix().pickup();var prior=NativePickupTest.marker(p);
        var old=new NativePickup.Observation(o.actor(),new NativeHarvest.SourceWitness(o.source().source(),prior,true),null,o.actorTrail(),o.dropTrail(),o.memberships());
        assertEquals(Reconciliation.UNPROVEN,classify(e,o.actor(),chest(e),old));
        assertEquals(Reconciliation.UNPROVEN,classify(e,new Witness(e.result().actor(),prior,true),chest(e),o));
    }
    @Test void repeatedOrForeignNativeFramesAreRejectedEvenWithEqualCounts() {
        var e=entry();var o=saved(e);var rows=new ArrayList<>(o.memberships());rows.set(1,rows.getFirst());
        assertNotEquals(Reconciliation.SAVED_COMPLETE,classify(e,o.actor(),chest(e),NativePickupTest.members(o,rows)));
        rows=new ArrayList<>(o.memberships());var r=rows.getLast();rows.set(rows.size()-1,NativePickupTest.witness(r,false,false,"f".repeat(64)));
        assertNotEquals(Reconciliation.SAVED_COMPLETE,classify(e,o.actor(),chest(e),NativePickupTest.members(o,rows)));
    }
    @Test void savedPreparedDepositProvesNoNewDepositWhileRetainingTheOriginalPickupCustody() {
        var complete=entry();var intent=complete.intent();var prepared=new Entry(intent,null);var p=intent.pickupPrefix().pickup();
        var dMarker=new Marker(prepared.token(),intent.digest(),MarkerPhase.PREPARED,"");var pMarker=NativePickupTest.marker(p);
        var original=saved(complete);var rows=original.memberships().stream().map(r->new NativePickup.MembershipWitness(r.member(),r.incarnation(),
                r.member().role()==NativePickup.Role.ACTOR?intent.actor().revision():r.revision(),pMarker,true,r.savedPresent(),r.currentPresent(),r.frameDigest())).toList();
        var o=new NativePickup.Observation(new Witness(intent.actor(),dMarker,true),new NativeHarvest.SourceWitness(p.result().source(),pMarker,true),null,
                new NativePickup.TrailWitness(intent.pickupPrefix().actorTrail(),pMarker,true),new NativePickup.TrailWitness(p.intent().dropTrail(),pMarker,true),rows);
        assertEquals(Reconciliation.PREPARED_NO_EFFECT,classify(prepared,o.actor(),new Witness(intent.chest(),dMarker,true),o));
        var verified=new Entry(intent,null,new Verification(Reconciliation.PREPARED_NO_EFFECT,intent.actor(),intent.chest(),dMarker,dMarker,UUID.randomUUID(),100,o));
        assertEquals(verified,decode(encode(verified)));assertEquals(1,intent.actor().slots().stream().mapToLong(Slot::count).sum());
        assertTrue(intent.chest().slots().stream().allMatch(slot->slot.count()==0));
    }
    @Test void savedActorMovementAfterDepositRequiresAllDepartureAndArrivalFrames() {
        var e=entry();var o=saved(e);var old=o.actorTrail().trail();var next=new NativePickup.Chunk(old.current().dimension(),2,0);
        var path=new ArrayList<>(old.chunks());path.add(next);var trail=new NativePickup.Trail(old.entity(),old.incarnation(),path,next);
        var rows=new ArrayList<NativePickup.MembershipWitness>();
        for(var w:o.memberships())rows.add(w.member().role()==NativePickup.Role.ACTOR?NativePickupTest.witness(w,false,false,w.frameDigest()):w);
        rows.add(new NativePickup.MembershipWitness(new NativePickup.Member(NativePickup.Role.ACTOR,old.entity(),next),old.incarnation(),e.result().actor().revision(),marker(e),true,true,true,NativeDeposit.sha(next.toString())));
        var moved=new NativePickup.Observation(o.actor(),o.source(),null,new NativePickup.TrailWitness(trail,marker(e),true),o.dropTrail(),rows);
        assertEquals(Reconciliation.SAVED_COMPLETE,classify(e,o.actor(),chest(e),moved));
        assertNotEquals(Reconciliation.SAVED_COMPLETE,classify(e,o.actor(),chest(e),NativePickupTest.members(moved,rows.subList(1,rows.size()))));
    }
    static List<String> rules(Entry e,Witness actor,Witness chest,NativePickup.Observation o) {
        var rules=new ArrayList<String>();classify(e,actor,chest,o,rules::add);return rules;
    }
    @Test void aDepositVerdictNamesTheOneRuleThatDecidedIt() {
        var e=entry();var o=saved(e);var p=e.intent().pickupPrefix().pickup();var prior=NativePickupTest.marker(p);var s=o.source().source();
        assertEquals(List.of(),rules(e,o.actor(),chest(e),o));
        assertEquals(List.of("participants:not-loaded"),rules(e,o.actor(),null,o));
        assertEquals(List.of("participants:marker"),rules(e,new Witness(e.result().actor(),prior,true),chest(e),o));
        assertEquals(List.of("joined:not-loaded"),rules(e,o.actor(),chest(e),null));
        var replacement=new NativeHarvest.Source(s.dimension(),s.x(),s.y(),s.z(),UUID.randomUUID(),s.revision(),s.state());
        assertEquals(List.of("joined:source"),rules(e,o.actor(),chest(e),
                new NativePickup.Observation(o.actor(),new NativeHarvest.SourceWitness(replacement,marker(e),true),null,o.actorTrail(),o.dropTrail(),o.memberships())));
        assertEquals(List.of("joined:source-marker"),rules(e,o.actor(),chest(e),
                new NativePickup.Observation(o.actor(),new NativeHarvest.SourceWitness(s,prior,true),null,o.actorTrail(),o.dropTrail(),o.memberships())));
        var drop=p.intent().harvest().result().drops().getFirst();
        assertEquals(List.of("joined:live-drop"),rules(e,o.actor(),chest(e),
                new NativePickup.Observation(o.actor(),o.source(),new NativeHarvest.DropWitness(drop,marker(e),true),o.actorTrail(),o.dropTrail(),o.memberships())));
        var rows=new ArrayList<>(o.memberships());rows.set(1,rows.getFirst());
        assertEquals(List.of("joined:membership-duplicate"),rules(e,o.actor(),chest(e),NativePickupTest.members(o,rows)));
        rows=new ArrayList<>(o.memberships());rows.set(rows.size()-1,NativePickupTest.witness(rows.getLast(),true,true,rows.getLast().frameDigest()));
        assertEquals(List.of("joined:membership-presence"),rules(e,o.actor(),chest(e),NativePickupTest.members(o,rows)));
    }
    @Test void aReconciliationCarriesTheRuleThatDecidedIt() {
        var e=entry();var o=saved(e);var lineage=new NativePickup.Observation[]{o};
        var port=new DepositEvidenceStore.NativePort() {
            public boolean current(Intent intent){throw new AssertionError("No recovery mutation");}public Result execute(Intent intent){throw new AssertionError("No replay");}
            public Witness restored(Participant expected){return expected.kind()==Kind.ACTOR?o.actor():chest(e);}
            public NativePickup.Observation restoredLineage(Entry entry){return lineage[0];}
        };
        var store=new DepositEvidenceStore(new DepositJournal.Snapshot(e.intent().key().world(),UUID.randomUUID(),1,List.of(e)),(a,b)->new CompletableFuture<>(),port,Clock.fixed(Instant.ofEpochMilli(100),ZoneOffset.UTC),30_000,false);
        assertNull(store.reconcile(e.intent().key()).rule());
        lineage[0]=null;var waiting=store.reconcile(e.intent().key());
        assertEquals(Reconciliation.WAIT_WORLD,waiting.result());assertEquals("joined:not-loaded",waiting.rule());
    }
    @Test void verificationPublicationWaitsForItsOwnDurableAcknowledgementAndNeverExecutes() {
        var e=entry();var o=saved(e);var pending=new CompletableFuture<DepositJournal.Snapshot>();var next=new DepositJournal.Snapshot[1];
        var port=new DepositEvidenceStore.NativePort() {
            public boolean current(Intent intent){throw new AssertionError("No recovery mutation");}public Result execute(Intent intent){throw new AssertionError("No replay");}
            public Witness restored(Participant expected){return expected.kind()==Kind.ACTOR?o.actor():chest(e);}
            public NativePickup.Observation restoredLineage(Entry entry){return o;}
        };
        var store=new DepositEvidenceStore(new DepositJournal.Snapshot(e.intent().key().world(),UUID.randomUUID(),1,List.of(e)),(a,b)->{next[0]=b;return pending;},port,Clock.fixed(Instant.ofEpochMilli(100),ZoneOffset.UTC),30_000,false);
        var proof=store.reconcile(e.intent().key());assertEquals(Reconciliation.SAVED_COMPLETE,proof.result());assertEquals(DepositEvidenceStore.Code.PENDING,store.verify(proof));
        assertTrue(store.protectedJobs().contains(e.intent().key().root()));pending.complete(next[0]);store.tick();
        assertEquals(DepositEvidenceStore.Code.RESOLVED,store.verify(proof));assertTrue(store.protectedJobs().isEmpty());
    }
}
