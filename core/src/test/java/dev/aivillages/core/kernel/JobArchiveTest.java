package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.runtime.persistence.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import java.io.IOException;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import static dev.aivillages.core.kernel.Jobs.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic owner/storage contracts only; these are not native Minecraft recovery results. */
final class JobArchiveTest {
    @TempDir Path world;
    final JobLifecycleStoreTest.Scene s=new JobLifecycleStoreTest.Scene();
    final LeaseArchiveTest.Background background=new LeaseArchiveTest.Background();
    long references=1,leaseRevision=1;
    Set<UUID> pins=Set.of();
    Job completed(){return s.report(s.assign(s.create(1)),1,ExecutionStatus.SUCCEEDED);}
    void completed(int count){for(int n=0;n<count;n++)completed();}
    ClosureBundle attach(ArchiveWriter writer)throws Exception {
        JobHistory history=new JobHistory(()->s.memory.state,writer);history.refresh(s.memory.state);
        return new ClosureBundle(history,new JobArchive(s.store,history,writer,new ArchiveService(writer,background),PersistencePolicy.defaults()));
    }
    record ClosureBundle(JobHistory history,JobArchive archive) { }
    @Test void structuredArchiveRowsKeepLegacyBytesAndRejectNestedUnknownsAndWrongCustody()throws Exception {
        completed(3);Snapshot component=s.store.snapshot();byte[] original=JobHistoryCodec.encode(component);
        var envelope=StrictJson.object(new String(original,java.nio.charset.StandardCharsets.UTF_8));
        var rows=(List<?>)envelope.get("jobs");
        for(int n=0;n<rows.size();n++)assertEquals(JobCodec.job(component.jobs().get(n)),StrictJson.canonical(rows.get(n)));
        assertEquals(component.jobs(),JobHistoryCodec.decode(original,s.world).jobs());
        @SuppressWarnings("unchecked") var row=(Map<String,Object>)rows.getFirst();row.put("unknownNestedField",1L);
        byte[] unknown=StrictJson.canonical(envelope).getBytes(java.nio.charset.StandardCharsets.UTF_8);
        assertThrows(StrictJson.Invalid.class,()->JobHistoryCodec.decode(unknown,s.world));
        row.remove("unknownNestedField");
        @SuppressWarnings("unchecked") var attempt=(Map<String,Object>)((List<?>)row.get("attempts")).getFirst();
        @SuppressWarnings("unchecked") var request=(Map<String,Object>)attempt.get("request");request.put("unknownScopeField",1L);
        byte[] unknownScope=StrictJson.canonical(envelope).getBytes(java.nio.charset.StandardCharsets.UTF_8);
        assertThrows(StrictJson.Invalid.class,()->JobHistoryCodec.decode(unknownScope,s.world));request.remove("unknownScopeField");
        @SuppressWarnings("unchecked") var custody=(Map<String,Object>)((List<?>)envelope.get("custody")).getFirst();custody.put("disposition","NO_EFFECT");
        byte[] wrong=StrictJson.canonical(envelope).getBytes(java.nio.charset.StandardCharsets.UTF_8);
        assertThrows(IllegalArgumentException.class,()->JobHistoryCodec.decode(wrong,s.world));
        byte[] noncanonical=(" "+new String(original,java.nio.charset.StandardCharsets.UTF_8)).getBytes(java.nio.charset.StandardCharsets.UTF_8);
        assertThrows(IllegalArgumentException.class,()->JobHistoryCodec.decode(noncanonical,s.world));
    }
    JobArchive.Closure closure(){return new JobArchive.Closure(s.store.snapshot().revision(),leaseRevision,references,pins,true);}
    void compact(JobArchive archive)throws Exception {
        archive.step(closure(),true);background.run();archive.step(closure(),true);
        if(!s.store.ready()){s.store.tick();archive.step(closure(),true);}
        assertTrue(s.store.ready(),archive.status().toString());
    }
    @Test void realOldCapacityCheckPrecedesArchivalAndHotLimitsRemainUnchanged()throws Exception {
        completed(64);Snapshot full=s.store.snapshot();
        var refused=s.store.create(UUID.randomUUID(),UUID.randomUUID(),JobLifecycleStoreTest.request(s.actor,1),s.owner,
                JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(11_000),List.of());
        assertEquals(Reason.STORAGE_LIMIT_REACHED,refused.reason());assertEquals(full,s.store.snapshot());
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());
            for(int n=0;n<40;n++){completed();if(s.store.snapshot().jobs().size()>=48)compact(owners.archive());}
            assertTrue(owners.archive().status().evicted()>=56);assertTrue(s.store.snapshot().jobs().size()<64);
            assertEquals(Settings.defaults(),s.store.settings());assertEquals(32,s.store.settings().active());
            assertEquals(104,owners.history().read().jobs().size());
            var ids=new HashSet<UUID>();int offset=0;
            for(int n=0;n<27;n++) {
                var page=s.store.historyRoots(s.owner,offset,4);page.jobs().forEach(j->assertTrue(ids.add(j.id())));offset=page.nextOffset();
                if(!page.more())break;
            }
            assertEquals(104,ids.size());assertTrue(s.store.historyRoots(s.foreign,0,4).jobs().isEmpty());
        }
    }
    @Test void archiveAcknowledgementPrecedesHotPublicationAndExactPrivateReadSurvives()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);var events=new ArrayList<JobArchive.Point>();owners.archive().observe(events::add);
            owners.archive().step(closure(),true);background.run();
            assertEquals(48,s.store.snapshot().jobs().size());assertEquals(old,owners.history().archived(old.id()));
            owners.archive().step(closure(),true);assertFalse(s.store.ready());assertEquals(48,s.store.snapshot().jobs().size());
            s.store.tick();owners.archive().step(closure(),true);assertEquals(32,s.store.snapshot().jobs().size());
            assertEquals(old,s.store.query(old.id(),s.owner));assertEquals(old,s.store.bySubmission(old.submissionId(),s.owner).orElseThrow());
            assertThrows(SecurityException.class,()->s.store.query(old.id(),s.foreign));assertTrue(s.store.bySubmission(old.submissionId(),s.foreign).isEmpty());
            assertEquals(List.of(JobArchive.Point.ARCHIVE_ACKNOWLEDGED,JobArchive.Point.BEFORE_HOT_PUBLICATION,JobArchive.Point.AFTER_HOT_ACKNOWLEDGEMENT),events);
            assertTrue(s.store.settledSubmission(old.submissionId()));
        }
    }
    @Test void unresolvedAttemptAndWholeLiveDependencyClosureRemainPinned()throws Exception {
        Job uncertain=s.report(s.assign(s.create(2),JobLifecycleStoreTest.actor(),JobLifecycleStoreTest.limits(11_000)),1,null);
        Job producer=completed();Job child=s.create(1,List.of(producer.id()));completed(45);
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());
            assertTrue(s.store.snapshot().jobs().containsAll(List.of(uncertain,producer,child)));
            assertNull(owners.history().archived(uncertain.id()));assertNull(owners.history().archived(producer.id()));
            assertTrue(owners.archive().status().evicted()>0);
        }
    }
    @Test void pendingPublicationAndExplicitReaderPinsCannotBeCollected()throws Exception {
        completed(48);Job pinned=s.store.snapshot().jobs().getFirst();pins=Set.of(pinned.id());
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());assertNull(owners.history().archived(pinned.id()));
            completed(16);s.memory.hold=true;Job current=s.store.snapshot().jobs().stream().filter(j->j.state()==State.SUCCEEDED).findFirst().orElseThrow();
            // A fresh admission is deliberately left awaiting the original storage acknowledgement.
            s.store.create(UUID.randomUUID(),UUID.randomUUID(),JobLifecycleStoreTest.request(s.actor,1),s.owner,
                    JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(11_000),List.of());
            Snapshot before=s.store.snapshot();owners.archive().step(closure(),true);assertTrue(background.work.isEmpty());assertEquals(before,s.store.snapshot());
            assertEquals(State.SUCCEEDED,current.state());s.memory.release();s.settle();
        }
    }
    @Test void readerWindowExpiringAtManifestBackupKeepsHistoryAvailable()throws Exception {
        // A recent settlement crosses the 100 tick boundary while another component is being copied.
        var recent=new RecentSettlements();
        Job active=s.assign(s.create(1));
        recent.observe(10,List.of(active));
        Job settled=s.report(active,1,ExecutionStatus.SUCCEEDED);
        completed(47);
        recent.observe(11,s.store.snapshot().jobs());
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);
            var archive=owners.archive();
            var backup=new CountDownLatch(1);
            var resume=new CountDownLatch(1);
            writer.observePublication(point->{
                if(point!=ArchiveWriter.Point.AFTER_BACKUP)return;
                backup.countDown();
                try { if(!resume.await(5,TimeUnit.SECONDS))throw new IOException("Missing owner step"); }
                catch(InterruptedException interrupted){throw new IOException(interrupted);}
            });
            long expires=11+RecentSettlements.TICKS;
            pins=recent.pins(expires-1,archive.capturing());
            assertEquals(Set.of(settled.id()),pins);
            archive.step(closure(),true);
            assertTrue(archive.capturing());
            var writing=Thread.ofPlatform().start(background.work.remove());
            try {
                assertTrue(backup.await(5,TimeUnit.SECONDS));
                pins=recent.pins(expires,archive.capturing());
                archive.step(closure(),true);
            } finally {resume.countDown();writing.join();}
            archive.step(closure(),true);
            assertFalse(writer.readOnly(),"Reader expiry changed the publication fence");
            assertTrue(owners.history().ready());
            assertNull(owners.history().archived(settled.id()));
            s.store.tick();
            archive.step(closure(),true);
            assertTrue(archive.status().evicted()>0);
            assertTrue(s.store.snapshot().jobs().contains(settled));
            assertTrue(s.store.ready());
            assertTrue(recent.pins(expires+1,archive.capturing()).isEmpty());
        }
    }
    @Test void changedClosureAfterAcknowledgementPreservesHotRowsAndExactExtraCopy()throws Exception {
        completed(48);Snapshot before=s.store.snapshot();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);owners.archive().step(closure(),true);background.run();references++;
            owners.archive().step(closure(),true);assertEquals(before,s.store.snapshot());assertEquals(0,owners.archive().status().evicted());
            compact(owners.archive());assertEquals(16,owners.archive().status().evicted());
        }
    }
    @Test void archivedDependencyIsImportedWithItsFullImmutableClosureBeforeNewUse()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());
            Job next=s.create(1,List.of(old.id()));assertEquals(State.READY,next.state());assertTrue(s.store.snapshot().jobs().contains(old));
            assertEquals(old,s.store.query(old.id(),s.owner));
            assertEquals(Reason.STALE_OBSERVATION,s.store.charge(old.id(),old.guard(),Map.of(Budgets.Kind.CALLS,1L),s.owner).reason());
            s.report(s.assign(next),1,ExecutionStatus.SUCCEEDED);completed(14);compact(owners.archive());
            assertEquals(old,s.store.query(old.id(),s.owner));assertEquals(State.SUCCEEDED,s.store.query(next.id(),s.owner).state());
            assertFalse(owners.archive().readOnly());
        }
    }
    @Test void originalReceiptsAreIdempotentAndConflictingReplayCannotRecreateOrSpendHistory()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();var a=old.current();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());Snapshot before=s.store.snapshot();
            assertEquals(Code.DUPLICATE,s.store.recordExecutionResult(old.id(),old.guard(),new Report(a.id(),a.generation(),a.effects(),a.usage(),a.receipts(),a.terminal()),s.owner).code());
            assertEquals(Reason.STALE_OBSERVATION,s.store.recordExecutionResult(old.id(),old.guard(),new Report(a.id(),a.generation(),a.effects()+1,a.usage(),a.receipts(),a.terminal()),s.owner).reason());
            assertEquals(Reason.REQUEST_INVALID,s.store.create(UUID.randomUUID(),old.submissionId(),old.request().request(),s.owner,
                    old.request().observation(),old.allowance(),List.of()).reason());assertEquals(before,s.store.snapshot());
            Job ready=s.create(1);Snapshot admission=s.store.snapshot();
            assertEquals(Reason.REQUEST_INVALID,s.store.assign(ready.id(),ready.guard(),a.id(),s.actor,JobLifecycleStoreTest.REF,List.of(JobLifecycleStoreTest.REF),ready.allowance(),s.owner).reason());
            assertEquals(admission,s.store.snapshot());assertTrue(s.store.ready());
            Job fresh=s.assign(ready);var b=fresh.current();
            assertEquals(Reason.REQUEST_INVALID,s.store.pin(fresh.id(),fresh.guard(),a.executions().getFirst(),s.owner).reason());assertTrue(s.store.ready());
            var receipts=new ArrayList<>(JobLifecycleStoreTest.receipts(b,1));
            var r=receipts.getFirst();receipts.set(0,new CropDelivery.CropReceipt(a.receipts().getFirst().receiptId(),r.runId(),r.batchId(),r.actor(),r.source(),r.destination(),r.stage(),r.wheat()));
            assertEquals(Reason.REQUEST_INVALID,s.store.recordExecutionResult(fresh.id(),fresh.guard(),new Report(b.id(),b.generation(),1,Map.of(),receipts,null),s.owner).reason());
        }
    }
    @Test void archivedOutcomeAccomplishmentAndKnowledgeSourcesKeepTheOriginalProof()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();
        var citizens=new CitizenRegistry.Snapshot(s.world,1,List.of(new CitizenRegistry.Citizen(s.actor,s.owner,null,CitizenRegistry.Availability.LOADED)),null);
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);var source=JobOutcomeSource.withHistory(owners.history()::read,()->citizens);
            try(var ledger=AccomplishmentLedger.open(world,s.world,source,new RetentionRoots())) {
                assertEquals(Accomplishments.Code.APPLIED,ledger.recordOutcomes(List.of(Accomplishments.OutcomeRef.of(old)),()->false).code());
                var access=KnowledgeAccessSource.withHistory(()->s.memory.state,()->citizens,ledger::snapshot,owners.history()::read);
                var prior=ledger.query(s.actor,s.owner,16);compact(owners.archive());
                assertEquals(old,source.readDelivery(Accomplishments.OutcomeRef.of(old),new JobOutcomeSource.Work(8192)).job());
                assertEquals(old,access.verified(old.id(),new JobOutcomeSource.Work(8192)));
                assertEquals(Accomplishments.Code.DUPLICATE,ledger.recordOutcomes(List.of(Accomplishments.OutcomeRef.of(old)),()->false).code());
                assertEquals(prior,ledger.query(s.actor,s.owner,16));assertTrue(ledger.query(s.actor,s.foreign,16).evidence().isEmpty());
            }
        }
    }
    @Test void repeatedColdReadersRetainOriginalDeadlineBudgetIdentityAndDenyForeignLookup()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {compact(attach(writer).archive());}
        for(int n=0;n<3;n++)try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var history=new JobHistory(()->s.memory.state,writer);history.refresh(s.memory.state);
            var cold=new JobLifecycleStore(s.memory.state,s.memory,JobLifecycleStore.privateJobs((a,c)->c.equals(s.owner)),c->{},
                    id->Optional.of(CropDelivery.SPEC),JobLifecycleStoreTest.environment(),s.clock,Settings.defaults(),false);
            new JobArchive(cold,history,writer,new ArchiveService(writer,background),PersistencePolicy.defaults());
            assertEquals(old,cold.query(old.id(),s.owner));assertEquals(old.allowance(),cold.query(old.id(),s.owner).allowance());
            assertEquals(old.usage(),cold.query(old.id(),s.owner).usage());assertThrows(SecurityException.class,()->cold.query(old.id(),s.foreign));
        }
    }
    @Test void missingRequiredSegmentFencesHistoryWithoutProvingAbsenceOrRemovingHotRows()throws Exception {
        completed(48);Job old=s.store.snapshot().jobs().getFirst();Path segment;
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            compact(attach(writer).archive());segment=world.resolve(ArchiveHistory.RELATIVE_PATH).resolve(writer.snapshot().segments().getFirst().digest()+".seg");
        }
        Files.move(segment,world.resolve("preserved-missing.seg"));Snapshot before=s.memory.state;
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var history=new JobHistory(()->s.memory.state,writer);assertThrows(IOException.class,()->history.refresh(s.memory.state));
            assertTrue(history.failed());assertThrows(IllegalStateException.class,()->history.archived(old.id()));assertEquals(before,s.memory.state);
        }
    }
    @Test void partialUnresolvedAllocationKeepsBothProducerAndDemandHot()throws Exception {
        Job producer=completed(),demand=s.create(2);var a=producer.current();
        var receipt=a.receipts().stream().filter(r->r.stage()==CropDelivery.Stage.DEPOSIT).findFirst().orElseThrow();
        var allocation=new Allocation(UUID.randomUUID(),producer.id(),a.id(),receipt.receiptId(),demand.id(),1);
        assertEquals(Code.PENDING,s.store.allocate(allocation,demand.guard(),s.owner).code());s.settle();completed(46);
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);compact(owners.archive());
            assertNull(owners.history().archived(producer.id()));assertNull(owners.history().archived(demand.id()));
            assertTrue(s.store.snapshot().allocations().contains(allocation));assertEquals(State.READY,s.store.query(demand.id(),s.owner).state());
        }
    }
    @Test void closedAllocationClosureKeepsReplayAndTheOriginalUnspentReceiptBound()throws Exception {
        Job producer=s.report(s.assign(s.create(2)),2,ExecutionStatus.SUCCEEDED),demand=s.create(1);var attempt=producer.current();
        var receipt=attempt.receipts().stream().filter(r->r.stage()==CropDelivery.Stage.DEPOSIT).findFirst().orElseThrow();
        var old=new Allocation(UUID.randomUUID(),producer.id(),attempt.id(),receipt.receiptId(),demand.id(),1);
        assertEquals(Code.PENDING,s.store.allocate(old,demand.guard(),s.owner).code());s.settle();completed(46);
        var pin=new HashSet<UUID>();for(Job job:s.store.snapshot().jobs())if(!job.id().equals(producer.id()) && !job.id().equals(demand.id()))pin.add(job.id());pins=Set.copyOf(pin);
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            var owners=attach(writer);
            for(int n=0;n<3 && owners.history().archived(producer.id())==null;n++)compact(owners.archive());
            assertEquals(producer,owners.history().archived(producer.id()));assertEquals(old,owners.history().allocation(old.id()));
            Snapshot before=s.store.snapshot();assertEquals(Code.DUPLICATE,s.store.allocate(old,demand.guard(),s.owner).code());assertEquals(before,s.store.snapshot());
            Job next=s.create(1);var remaining=new Allocation(UUID.randomUUID(),producer.id(),attempt.id(),receipt.receiptId(),next.id(),1);
            assertEquals(Reason.REQUEST_INVALID,s.store.allocate(new Allocation(old.id(),producer.id(),attempt.id(),receipt.receiptId(),next.id(),1),next.guard(),s.owner).reason());
            assertTrue(s.store.ready());assertEquals(Code.PENDING,s.store.allocate(remaining,next.guard(),s.owner).code());s.settle();
            assertEquals(State.SUCCEEDED,s.store.query(next.id(),s.owner).state());assertTrue(s.store.snapshot().allocations().containsAll(List.of(old,remaining)));
            Job excess=s.create(1);assertEquals(Reason.RESOURCE_MISSING,s.store.allocate(new Allocation(UUID.randomUUID(),producer.id(),attempt.id(),receipt.receiptId(),excess.id(),1),excess.guard(),s.owner).reason());
        }
    }
    @Test void finiteArchivePressurePreservesExactHistoryAndRefusesAtTheOriginalHotLimit()throws Exception {
        completed(48);var d=PersistencePolicy.defaults();
        var small=new PersistencePolicy(d.jobRows(),d.leaseRows(),d.jobBytes(),d.leaseBytes(),d.archiveBytes(),36,
                d.scanRows(),d.scanBytes(),d.deleteFiles(),d.eligibleAgeMillis(),d.pressurePercent(),d.reservedBytes(),d.reservations());
        try(var writer=ArchiveWriter.open(world,s.world,small)) {
            var owners=attach(writer);compact(owners.archive());completed(16);compact(owners.archive());completed(16);
            Snapshot before=s.store.snapshot();owners.archive().step(closure(),true);background.run();owners.archive().step(closure(),true);
            assertEquals("BACKPRESSURE",owners.archive().status().pressure());assertEquals(before,s.store.snapshot());assertTrue(s.store.ready());
            completed(16);assertEquals(64,s.store.snapshot().jobs().size());
            assertEquals(Reason.STORAGE_LIMIT_REACHED,s.store.create(UUID.randomUUID(),UUID.randomUUID(),JobLifecycleStoreTest.request(s.actor,1),s.owner,
                    JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(11_000),List.of()).reason());
            assertEquals(32,owners.history().size());assertEquals(96,owners.history().read().jobs().size());
        }
    }
    @ParameterizedTest @EnumSource(value=ArchiveWriter.Point.class,names={"BEFORE_CLEANUP","AFTER_CLEANUP"},mode=EnumSource.Mode.EXCLUDE)
    void everyArchivePublicationFailureKeepsTheOriginalHotJobs(ArchiveWriter.Point point)throws Exception {
        completed(48);Snapshot before=s.store.snapshot();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults(),p->{if(p==point)throw new IOException("fixture "+p);},java.time.Clock.systemUTC())) {
            var owners=attach(writer);owners.archive().step(closure(),true);background.run();owners.archive().step(closure(),true);
            assertEquals(before,s.store.snapshot());assertEquals(0,owners.archive().status().evicted());
            assertTrue(owners.archive().readOnly());assertFalse(s.store.ready());
            for(Job job:before.jobs())assertEquals(job,s.store.query(job.id(),s.owner));
        }
    }
    @Test void genericChecksumSuccessCannotMakeUnknownJobSchemaReadable()throws Exception {
        completed(48);Snapshot before=s.store.snapshot();
        try(var writer=ArchiveWriter.open(world,s.world,PersistencePolicy.defaults())) {
            byte[] payload="{\"schema\":99}".getBytes(java.nio.charset.StandardCharsets.UTF_8);var guard=new ArchiveFormat.Guard(before.revision(),1);
            assertTrue(writer.append(writer.snapshot(),ArchiveFormat.Owner.JOBS,guard,
                    List.of(new ArchiveFormat.Row(ArchiveFormat.Kind.HISTORY,JobHistoryCodec.id(payload),payload)),owner->guard).acknowledged());
            assertFalse(writer.readOnly());var history=new JobHistory(()->s.memory.state,writer);
            assertThrows(IOException.class,()->history.refresh(before));assertTrue(history.failed());assertEquals(before,s.store.snapshot());
        }
    }
    @Test void acknowledgedSharedKnowledgeNeedsNoInventedPerActorGrantButPersonalLearningStaysPinned() {
        Job job=completed();var actor=new KnowledgeAccess.Enrollment(s.actor,s.owner);
        var shared=new KnowledgeAccess.Snapshot(s.world,1,true,List.of(),List.of(JobLifecycleStoreTest.REF),List.of(),List.of(),List.of());
        assertTrue(JobArchive.learningAcknowledged(job,shared));
        var personal=new KnowledgeAccess.Snapshot(s.world,2,true,List.of(),shared.legacyMethods(),List.of(actor),List.of(),List.of());
        assertFalse(JobArchive.learningAcknowledged(job,personal));
        var attempt=job.current();var execution=attempt.executions().getFirst();
        var grant=new KnowledgeAccess.Grant(actor,execution.artifact(),actor,KnowledgeAccess.Origin.ACQUISITION,job.id(),attempt.id(),attempt.generation(),execution.runId(),job.revision());
        var learned=new KnowledgeAccess.Snapshot(s.world,3,true,List.of(),personal.legacyMethods(),List.of(actor),List.of(grant),List.of());
        assertTrue(JobArchive.learningAcknowledged(job,learned));assertFalse(JobArchive.learningAcknowledged(job,KnowledgeAccess.Snapshot.empty(s.world)));
        Job live=s.assign(s.create(1));assertFalse(JobArchive.learningAcknowledged(live,shared));
    }
}
