package dev.aivillages.core.kernel;

import org.junit.jupiter.api.*;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.*;
import java.io.IOException;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.atomic.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.KnowledgeAccess.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static org.junit.jupiter.api.Assertions.*;

class KnowledgeAccessStoreTest {
    @TempDir Path temp;
    static final ArtifactRef METHOD=JobLifecycleStoreTest.REF;
    static final ArtifactRef NEXT=new ArtifactRef(CropDelivery.ID,"b".repeat(64));
    static final class Methods implements KnowledgeAccessStore.Catalog {
        final Map<ArtifactRef,Reason> available=new LinkedHashMap<>();
        final Map<ArtifactRef,List<ArtifactRef>> closures=new HashMap<>();
        Methods(){available.put(METHOD,null);}
        public Decision usable(ArtifactRef method){return available.containsKey(method)?available.get(method)==null?Decision.allow():Decision.deny(available.get(method)):Decision.deny(Reason.ARTIFACT_INVALID);}
        public List<ArtifactRef> closure(ArtifactRef method){return closures.getOrDefault(method,List.of(method));}
        public List<ArtifactRef> admittedMethods(){return List.copyOf(available.keySet());}
    }
    static final class Fixture implements AutoCloseable {
        final AccomplishmentLedgerTest.Fixture f=new AccomplishmentLedgerTest.Fixture();
        final ActorRef teacher=f.scene.actor,learner=JobLifecycleStoreTest.actor();
        final Methods methods=new Methods();
        final AccomplishmentLedger ledger;
        final KnowledgeAccessSource source;
        final RetentionRoots roots=new RetentionRoots();
        final Path path;
        KnowledgeAccessStore access;
        Fixture(Path path)throws Exception{this.path=path;ledger=f.open(path);
            var teaching=f.successful(2);assertEquals(Accomplishments.Code.APPLIED,AccomplishmentLedgerTest.record(ledger,teaching).code());
            source=new KnowledgeAccessSource(()->f.override.get()==null?f.scene.memory.state:f.override.get(),f.citizens::get,ledger::snapshot);
            access=open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});enroll(learner,f.scene.owner);observe(true);assertEquals(Code.APPLIED,access.requirePersonalLearning(learner,f.scene.owner,()->false).code());}
        KnowledgeAccessStore open(Limits limits,KnowledgeAccessStore.TeachingSharing sharing,List<VersionTransfer> versions,KnowledgeAccessJournal.Faults faults)throws IOException{
            return KnowledgeAccessStore.open(path,f.scene.world,source,methods,f.scene.clock,roots,limits,sharing,versions,faults);}
        void enroll(ActorRef actor,TrustedContext owner){var old=f.citizens.get();var records=new ArrayList<>(old.citizens());
            records.add(new CitizenRegistry.Citizen(actor,owner,null,CitizenRegistry.Availability.LOADED));
            f.citizens.set(new CitizenRegistry.Snapshot(f.scene.world,old.revision()+1,records,null));}
        void observe(boolean presence){source.observe(f.citizens.get(),f.scene.memory.state,presence?Set.of(new Pair(teacher,learner)):Set.of());}
        Jobs.Job create(){UUID id=UUID.randomUUID();var result=f.scene.store.create(id,id,JobLifecycleStoreTest.request(learner,2),f.scene.owner,
                    JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(f.scene.clock.now+10000),List.of());
            assertTrue(result.accepted());f.scene.settle();observe(true);return f.scene.store.query(id,f.scene.owner);}
        Jobs.Job start(){var job=create();assertEquals(Code.APPLIED,access.startApprenticeship(job.id(),teacher,METHOD,f.scene.owner,()->false).code());return job;}
        Jobs.Job assign(Jobs.Job job){job=f.scene.assign(job,learner,job.allowance());observe(true);return job;}
        Jobs.Job complete(Jobs.Job job){job=f.scene.report(job,2,ExecutionStatus.SUCCEEDED);observe(true);
            assertEquals(Accomplishments.Code.APPLIED,AccomplishmentLedgerTest.record(ledger,job).code());return job;}
        Result finish(Jobs.Job job){return access.recordLearningOutcome(job.id(),f.scene.owner,()->false);}
        @Override public void close()throws Exception{access.close();ledger.close();}
    }
    @Test void migrationPreservesLegacyAbsentRowsAndRenamesWithoutGrantingFutureRevisions()throws Exception{
        try(var f=new Fixture(temp)){
            assertTrue(f.access.mayUse(f.teacher,METHOD,f.f.scene.owner));assertTrue(f.access.snapshot().grants().isEmpty());
            f.methods.available.put(NEXT,null);assertEquals(Reason.KNOWLEDGE_REQUIRED,f.access.evaluateUse(f.teacher,NEXT,f.f.scene.owner).reason());
            var saved=f.access.snapshot();f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});
            assertEquals(saved,f.access.snapshot());assertTrue(f.access.mayUse(f.teacher,METHOD,f.f.scene.owner));
            assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));assertEquals(Code.DUPLICATE,f.access.migrateSharedAccess(()->false).code());
        }
    }
    @Test void catalogDoesNotDisclosePersonalOrUnlearnedMethodsToAnotherOwner() throws Exception {
        try (var f = new Fixture(temp)) {
            var owner = f.f.scene.owner;
            var other = f.f.scene.foreign;
            assertTrue(f.access.knownMethods(other).isEmpty());
            var novice = JobLifecycleStoreTest.actor();
            f.enroll(novice, other);
            f.observe(true);
            assertTrue(f.access.knownMethods(other).contains(METHOD));
            assertEquals(Code.DENIED, f.access.requirePersonalLearning(novice, owner, () -> false).code());
            assertEquals(Code.APPLIED, f.access.requirePersonalLearning(novice, other, () -> false).code());
            f.methods.available.put(NEXT, null);
            assertTrue(f.access.knownMethods(other).isEmpty());
            assertTrue(f.access.knownMethods(owner).contains(METHOD));
            assertFalse(f.access.knownMethods(owner).contains(NEXT));
            f.methods.available.put(METHOD, Reason.ARTIFACT_INCOMPATIBLE);
            assertFalse(f.access.mayUse(f.teacher, METHOD, owner));
            assertTrue(f.access.knownMethods(owner).contains(METHOD));
        }
    }
    @Test void knownButUnlearnedAndIncompatibleAreDifferentFromSynthesisGaps()throws Exception{
        try(var f=new Fixture(temp)){
            assertEquals(Reason.KNOWLEDGE_REQUIRED,f.access.evaluateUse(f.learner,METHOD,f.f.scene.owner).reason());
            f.methods.available.put(METHOD,Reason.ARTIFACT_INCOMPATIBLE);
            assertEquals(Reason.ARTIFACT_INCOMPATIBLE,f.access.evaluateUse(f.learner,METHOD,f.f.scene.owner).reason());
            assertEquals(Reason.AUTHORITY_DENIED,f.access.evaluateUse(f.learner,METHOD,f.f.scene.foreign).reason());
        }
    }
    @Test void specificJobEligibilityCannotRecruitTeacherOrEscapeIntoOrdinaryExecution()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.start();var policy=f.access.policyForJob(job.id());
            assertTrue(policy.mayUse(f.learner,METHOD,f.f.scene.owner));assertFalse(policy.mayUse(f.teacher,METHOD,f.f.scene.owner));
            assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));
            assertFalse(f.access.policyForJob(UUID.randomUUID()).mayUse(f.learner,METHOD,f.f.scene.owner));
            job=f.assign(job);var e=job.current().executions().getFirst();var run=new RunCorrelation(e.runId(),METHOD,null);
            assertTrue(f.access.mayUseInRun(job.current().bound(),run,METHOD));
            assertFalse(f.access.mayUseInRun(job.current().bound(),new RunCorrelation(UUID.randomUUID(),METHOD,null),METHOD));
            assertFalse(f.access.mayUseInRun(job.current().bound(),run,NEXT));
            var altered=new ValidatedRequest(JobLifecycleStoreTest.request(f.learner,1),f.f.scene.owner,job.current().bound().observation());
            assertFalse(f.access.mayUseInRun(altered,run,METHOD));
        }
    }
    @Test void realJobReceiptsAndLedgerCompletionGrantOneReferenceAndPreserveAuthority()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));var owners=f.f.scene.memory.state;
            assertEquals(Code.APPLIED,f.finish(job).code());assertEquals(Code.DUPLICATE,f.finish(job).code());
            assertTrue(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));assertEquals(1,f.access.snapshot().grants().size());
            assertEquals(Stage.LEARNED,f.access.snapshot().practices().getFirst().stage());assertEquals(owners,f.f.scene.memory.state);
            assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.foreign));
            var grant=f.access.snapshot().grants().getFirst();assertEquals(job.id(),grant.job());assertEquals(job.current().executions().getFirst().runId(),grant.run());
            assertEquals(new Enrollment(f.teacher,f.f.scene.owner),grant.teacher());
        }
    }
    @Test void pendingOwnerEvidenceCannotBeNarratedIntoACompletion()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.assign(f.start());assertEquals(Code.PENDING,f.finish(job).code());
            job=f.f.scene.report(job,2,ExecutionStatus.SUCCEEDED);f.observe(true);
            assertEquals(Code.PENDING,f.finish(job).code());assertTrue(f.access.snapshot().grants().isEmpty());
            AccomplishmentLedgerTest.record(f.ledger,job);assertEquals(Code.APPLIED,f.finish(job).code());
        }
    }
    @Test void forgedSuccessfulStatusWithoutPhysicalReceiptsCannotGrantKnowledge()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));f.f.forged(job,a->AccomplishmentLedgerTest.attempt(a,List.of(),2,a.terminal()));
            assertEquals(Code.INVALID,f.finish(job).code());assertTrue(f.access.snapshot().grants().isEmpty());
        }
    }
    @Test void lossIsLatchedEvenIfTeacherReturnsBeforeJobCompletion()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.assign(f.start());f.observe(false);f.access.checkSupervision();
            f.observe(true);job=f.complete(job);assertEquals(Code.APPLIED,f.finish(job).code());
            assertEquals(Stage.STOPPED,f.access.snapshot().practices().getFirst().stage());assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));
        }
    }
    @ParameterizedTest @EnumSource(value=ExecutionStatus.class,names={"FAILED","CANCELLED","BLOCKED","INTERRUPTED"})
    void unsuccessfulPracticePreservesSpentResourcesWithoutPermanentLearning(ExecutionStatus outcome)throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.assign(f.start());job=f.f.scene.report(job,1,outcome);f.observe(true);
            var before=f.f.scene.memory.state;assertEquals(Code.APPLIED,f.finish(job).code());
            assertEquals(Stage.STOPPED,f.access.snapshot().practices().getFirst().stage());assertTrue(f.access.snapshot().grants().isEmpty());assertEquals(before,f.f.scene.memory.state);
            assertEquals(1,job.current().effects());
        }
    }
    @Test void qualificationIsExactMethodEvidenceAndTeacherKnowledgeNeverConfersLearnerPermissions()throws Exception{
        try(var f=new Fixture(temp)){
            assertTrue(f.access.evaluateTeaching(f.teacher,f.learner,METHOD,f.f.scene.owner).allowed());
            assertFalse(f.access.evaluateTeaching(f.learner,f.teacher,METHOD,f.f.scene.owner).allowed());
            f.methods.available.put(NEXT,null);assertFalse(f.access.evaluateTeaching(f.teacher,f.learner,NEXT,f.f.scene.owner).allowed());
            f.observe(false);assertEquals(Reason.ACTOR_UNAVAILABLE,f.access.evaluateTeaching(f.teacher,f.learner,METHOD,f.f.scene.owner).reason());
        }
    }
    @Test void teacherControlRevocationAtPendingPrimitiveBoundaryFencesThatAttempt()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.assign(f.start());var state=f.f.citizens.get();var foreign=f.f.scene.foreign;
            f.f.citizens.set(new CitizenRegistry.Snapshot(state.worldId(),state.revision()+1,state.citizens().stream()
                    .map(c->c.actor().equals(f.teacher)?new CitizenRegistry.Citizen(c.actor(),foreign,c.displayName(),c.availability()):c).toList(),null));
            f.observe(true);var e=job.current().executions().getFirst();
            assertFalse(f.access.mayContinue(job.current().bound(),new RunCorrelation(e.runId(),METHOD,null),Set.of(METHOD)));
            assertEquals(Code.APPLIED,f.finish(job).code());assertTrue(f.access.snapshot().grants().isEmpty());
        }
    }
    @Test void crossPrincipalStartAndPrivateQueriesAreDenied()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.create();assertEquals(Code.DENIED,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.foreign,()->false).code());
            assertThrows(SecurityException.class,()->f.access.grants(f.learner,f.f.scene.foreign,1));
        }
    }
    @Test void explicitCrossPrincipalTeachingRetainsTeacherOriginAndLearnerScope()throws Exception{
        try(var f=new Fixture(temp)){
            var old=f.f.citizens.get();f.f.citizens.set(new CitizenRegistry.Snapshot(old.worldId(),old.revision()+1,
                    old.citizens().stream().map(c->c.actor().equals(f.learner)?new CitizenRegistry.Citizen(c.actor(),f.f.scene.foreign,null,c.availability()):c).toList(),null));f.observe(true);
            assertEquals(Reason.AUTHORITY_DENIED,f.access.evaluateTeaching(f.teacher,f.learner,METHOD,f.f.scene.foreign).reason());
            f.access.close();f.access=f.open(Limits.defaults(),(teacher,learner,method)->teacher.owner().equals(f.f.scene.owner)&&learner.owner().equals(f.f.scene.foreign),List.of(),p->{});
            assertTrue(f.access.evaluateTeaching(f.teacher,f.learner,METHOD,f.f.scene.foreign).allowed());
            assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));
        }
    }
    @Test void committedGrantReloadAndTenThousandCompletionsDoNotGrowHistoryOrBodies()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));assertEquals(Code.APPLIED,f.finish(job).code());
            var before=f.access.snapshot();var state=temp.resolve(KnowledgeAccessStore.WORLD_RELATIVE_PATH).resolve("state.jsonl");var bytes=Files.readAllBytes(state);
            f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});
            for(int n=0;n<10000;n++)assertEquals(Code.DUPLICATE,f.finish(job).code());
            assertEquals(before,f.access.snapshot());assertArrayEquals(bytes,Files.readAllBytes(state));assertEquals(1,f.methods.available.size());
        }
    }
    @Test void restartOfPendingPracticeIsInterruptedWithoutReplayOrRetrospectiveGrant()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});
            assertEquals(Code.APPLIED,f.finish(job).code());assertEquals(Stage.STOPPED,f.access.snapshot().practices().getFirst().stage());
            assertEquals(Reason.INTERRUPTED.name(),f.access.snapshot().practices().getFirst().stoppedReason());assertTrue(f.access.snapshot().grants().isEmpty());
        }
    }
    @Test void manyLearnersShareOneImmutableMethodWithBoundedReferenceStorageAndNoModelPort()throws Exception{
        try(var f=new Fixture(temp)){
            var first=f.complete(f.assign(f.start()));assertEquals(Code.APPLIED,f.finish(first).code());
            for(int n=0;n<15;n++){
                var another=JobLifecycleStoreTest.actor();f.enroll(another,f.f.scene.owner);f.observe(true);
                assertEquals(Code.APPLIED,f.access.requirePersonalLearning(another,f.f.scene.owner,()->false).code());
                UUID id=UUID.randomUUID();assertTrue(f.f.scene.store.create(id,id,JobLifecycleStoreTest.request(another,2),f.f.scene.owner,
                        JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(11000),List.of()).accepted());f.f.scene.settle();
                f.source.observe(f.f.citizens.get(),f.f.scene.memory.state,Set.of(new Pair(f.teacher,another)));
                assertEquals(Code.APPLIED,f.access.startApprenticeship(id,f.teacher,METHOD,f.f.scene.owner,()->false).code());
                var j=f.f.scene.store.query(id,f.f.scene.owner);j=f.f.scene.assign(j,another,j.allowance());
                j=f.f.scene.report(j,2,ExecutionStatus.SUCCEEDED);f.source.observe(f.f.citizens.get(),f.f.scene.memory.state,Set.of(new Pair(f.teacher,another)));
                AccomplishmentLedgerTest.record(f.ledger,j);assertEquals(Code.APPLIED,f.access.recordLearningOutcome(id,f.f.scene.owner,()->false).code());
            }
            assertEquals(16,f.access.snapshot().grants().size());assertEquals(1,f.methods.available.size());
            assertTrue(Files.size(temp.resolve(KnowledgeAccessStore.WORLD_RELATIVE_PATH).resolve("state.jsonl"))<65536);
        }
    }
    @Test void acquisitionRequiresRealSuccessfulOwnerEvidenceAndDoesNotDuplicateSharedAccess()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.create()));assertEquals(Code.APPLIED,f.access.recordAcquisition(job.id(),()->false).code());
            assertEquals(Origin.ACQUISITION,f.access.snapshot().grants().getFirst().origin());assertEquals(Code.DUPLICATE,f.access.recordAcquisition(job.id(),()->false).code());
        }
    }
    @Test void incompatibleRevisionNeverInheritsLearningAndExplicitCompatiblePolicyIsRequired()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));f.finish(job);f.methods.available.put(NEXT,Reason.ARTIFACT_INCOMPATIBLE);
            assertEquals(Reason.ARTIFACT_INCOMPATIBLE,f.access.evaluateUse(f.learner,NEXT,f.f.scene.owner).reason());
            f.methods.available.put(NEXT,null);assertEquals(Reason.KNOWLEDGE_REQUIRED,f.access.evaluateUse(f.learner,NEXT,f.f.scene.owner).reason());
            assertEquals(Code.DENIED,f.access.migrateMethod(f.learner,METHOD,NEXT,f.f.scene.owner,()->false).code());
            f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(new VersionTransfer(METHOD,NEXT,"verified-compatible-v2")),p->{});
            assertEquals(Code.APPLIED,f.access.migrateMethod(f.learner,METHOD,NEXT,f.f.scene.owner,()->false).code());assertTrue(f.access.mayUse(f.learner,NEXT,f.f.scene.owner));
            assertEquals(Origin.COMPATIBLE_MIGRATION,f.access.snapshot().grants().getLast().origin());
        }
    }
    @Test void accessReferencesPinSharedBodiesJobsAndEvidenceBeforeUse()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.start();var pins=f.roots.snapshot().roots();assertTrue(pins.contains(WorldRetentionManager.artifact(METHOD)));
            assertTrue(pins.contains(new WorldRetentionManager.Key("jobs","records")));assertTrue(pins.contains(new WorldRetentionManager.Key("accomplishments","records")));
            assertEquals(Code.DUPLICATE,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());
        }
    }
    @Test void quotaRejectionAndCancelledPublicationLeaveExistingKnowledgeAndJobsUntouched()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.create();var before=f.access.snapshot();f.access.capacity(a->false);
            assertEquals(Code.LIMIT,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());assertEquals(before,f.access.snapshot());
            f.access.capacity(a->true);assertEquals(Code.CANCELLED,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->true).code());assertEquals(before,f.access.snapshot());
        }
    }
    @ParameterizedTest @ValueSource(ints={0,1})
    void activeAndHistoryLimitsHaveExactNAndOneOverNBoundaries(int maximum)throws Exception{
        try(var f=new Fixture(temp)){
            f.access.close();f.access=f.open(new Limits(512,maximum,maximum,1048576,8192),(t,l,m)->false,List.of(),p->{});
            for(int n=0;n<=maximum;n++){
                var job=f.create();assertEquals(n<maximum?Code.APPLIED:Code.LIMIT,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());
            }
            assertEquals(maximum,f.access.snapshot().practices().size());
        }
    }
    @ParameterizedTest @ValueSource(ints={0,1})
    void permanentGrantLimitDoesNotErasePracticeProof(int maximum)throws Exception{
        try(var f=new Fixture(temp)){
            f.access.close();f.access=f.open(new Limits(maximum,64,8,1048576,8192),(t,l,m)->false,List.of(),p->{});
            var job=f.complete(f.assign(f.start()));assertEquals(maximum==0?Code.LIMIT:Code.APPLIED,f.finish(job).code());
            assertEquals(maximum,f.access.snapshot().grants().size());
        }
    }
    @ParameterizedTest @EnumSource(KnowledgeAccessJournal.Point.class)
    void interruptedPublicationPreservesCommittedGrantOrInactiveOriginals(KnowledgeAccessJournal.Point point)throws Exception{
        try(var f=new Fixture(temp)){
            var fault=new AtomicBoolean();f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{if(fault.get()&&p==point)throw new IOException("fault");});
            var job=f.complete(f.assign(f.start()));fault.set(true);assertEquals(Code.UNAVAILABLE,f.finish(job).code());assertTrue(f.access.readOnly());
            f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});
            if(point==KnowledgeAccessJournal.Point.AFTER_REPLACE){assertTrue(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));assertEquals(Code.DUPLICATE,f.finish(job).code());}
            else assertTrue(f.access.snapshot().grants().isEmpty());
        }
    }
    @Test void unknownOrCorruptEnvelopeIsPreservedInactiveAndNeverOverwritten()throws Exception{
        try(var f=new Fixture(temp)){
            var state=temp.resolve(KnowledgeAccessStore.WORLD_RELATIVE_PATH).resolve("state.jsonl");f.access.close();
            var original=Files.readAllBytes(state);var future=new String(original,java.nio.charset.StandardCharsets.UTF_8).replace("\"schema\":1","\"schema\":9").getBytes(java.nio.charset.StandardCharsets.UTF_8);
            Files.write(state,future);f.access=f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{});assertTrue(f.access.readOnly());assertArrayEquals(future,Files.readAllBytes(state));
        }
    }
    @Test void writerOwnershipExcludesConcurrentWriterAndExternalReplacement()throws Exception{
        try(var f=new Fixture(temp)){
            assertThrows(IOException.class,()->f.open(Limits.defaults(),(t,l,m)->false,List.of(),p->{}));
            var state=temp.resolve(KnowledgeAccessStore.WORLD_RELATIVE_PATH).resolve("state.jsonl");Files.writeString(state,"changed");var job=f.create();
            assertEquals(Code.UNAVAILABLE,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());assertEquals("changed",Files.readString(state));
        }
    }
    @ParameterizedTest @ValueSource(ints={-1,513,Integer.MAX_VALUE})
    void invalidAndOverflowLimitsAreRejected(int maximum){assertThrows(IllegalArgumentException.class,()->new Limits(maximum,64,8,1048576,8192));}
    @Test void strictFormatRejectsStringCountersUnknownFieldsAndDuplicateRows()throws Exception{
        try(var f=new Fixture(temp)){
            byte[] valid=KnowledgeAccessCodec.encode(f.access.snapshot());assertEquals(f.access.snapshot(),KnowledgeAccessCodec.decode(valid,f.f.scene.world));
            var text=new String(valid,java.nio.charset.StandardCharsets.UTF_8);
            assertThrows(IOException.class,()->KnowledgeAccessCodec.decode(text.replace("\"revision\":"+f.access.snapshot().revision(),"\"revision\":\"1\"").getBytes(java.nio.charset.StandardCharsets.UTF_8),f.f.scene.world));
            assertThrows(IOException.class,()->KnowledgeAccessCodec.decode(text.replace("\"revision\":"+f.access.snapshot().revision(),"\"other\":1,\"revision\":1").getBytes(java.nio.charset.StandardCharsets.UTF_8),f.f.scene.world));
        }
    }
    @Test void missingPersonalRowPreservesInitialSharedPolicyButExplicitNewApprenticeRequiresLearning()throws Exception{
        try(var f=new Fixture(temp)){
            var fresh=JobLifecycleStoreTest.actor();f.enroll(fresh,f.f.scene.owner);f.observe(true);
            assertTrue(f.access.mayUse(fresh,METHOD,f.f.scene.owner));
            assertEquals(Code.APPLIED,f.access.requirePersonalLearning(fresh,f.f.scene.owner,()->false).code());
            assertEquals(Reason.KNOWLEDGE_REQUIRED,f.access.evaluateUse(fresh,METHOD,f.f.scene.owner).reason());
            assertEquals(Code.DENIED,f.access.requirePersonalLearning(f.teacher,f.f.scene.owner,()->false).code());
            assertTrue(f.access.mayUse(f.teacher,METHOD,f.f.scene.owner));
        }
    }
    @ParameterizedTest @ValueSource(ints={0,1,2})
    void startWorkAllowanceIsCheckedAtZeroNAndOneOverN(int maximum)throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.create();f.access.close();f.access=f.open(new Limits(512,64,8,1048576,maximum),(t,l,m)->false,List.of(),p->{});
            assertEquals(maximum<2?Code.LIMIT:Code.APPLIED,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());
        }
    }
    @ParameterizedTest @ValueSource(ints={0,1})
    void encodedByteBudgetAcceptsExactNAndRejectsOneByteOverN(int less)throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.create();var old=f.access.snapshot();
            var practice=new Practice(job.id(),new Enrollment(f.teacher,f.f.scene.owner),new Enrollment(f.learner,f.f.scene.owner),METHOD,List.of(METHOD),
                    KnowledgeAccessCodec.sha(RequestCodec.encode(job.request().request()).getBytes(java.nio.charset.StandardCharsets.UTF_8)),1,job.allowance().deadlineEpochMillis(),Stage.PRACTICING,"");
            int bytes=KnowledgeAccessCodec.encode(new Snapshot(old.world(),old.revision()+1,true,old.legacyCitizens(),old.legacyMethods(),old.personalCitizens(),old.grants(),List.of(practice))).length;
            f.access.close();f.access=f.open(new Limits(512,64,8,bytes-less,8192),(t,l,m)->false,List.of(),p->{});
            assertEquals(less==0?Code.APPLIED:Code.LIMIT,f.access.startApprenticeship(job.id(),f.teacher,METHOD,f.f.scene.owner,()->false).code());
        }
    }
    @Test void registeredReaderAndDeferredMigrationAccountThroughExistingRetentionPolicy()throws Exception{
        try(var f=new Fixture(temp)){
            assertTrue(SaveCompatibility.registered().readable(new SaveCompatibility.Format(KnowledgeAccess.DOMAIN,1)));
            assertFalse(SaveCompatibility.registered().readable(new SaveCompatibility.Format(KnowledgeAccess.DOMAIN,2)));
            Path another=temp.resolve("bounded-new-owner");try(var unmigrated=KnowledgeAccessStore.openUnmigrated(another,f.f.scene.world,f.source,f.methods,f.f.scene.clock,new RetentionRoots())){
                unmigrated.capacity(a->false);assertEquals(Code.LIMIT,unmigrated.migrateSharedAccess(()->false).code());assertFalse(unmigrated.snapshot().migrated());
                assertFalse(Files.exists(another.resolve(KnowledgeAccessStore.WORLD_RELATIVE_PATH).resolve("state.jsonl")));
            }
        }
    }

    @Test void resolverKeepsKnownUnlearnedMethodsBlockedAndPreservesIncompatibilityWithoutSynthesis()throws Exception{
        try(var f=new Fixture(temp)){
            var request=new ValidatedRequest(JobLifecycleStoreTest.request(f.learner,2),f.f.scene.owner,JobLifecycleStoreTest.observation());
            var incompatible=new AtomicBoolean();
            var candidate=new VersionedSkillRepository.Candidate(METHOD,AdmissionStatus.ADMITTED,new Compatibility(METHOD,CompatibilityStatus.COMPATIBLE,List.of(),"minecraft-26.3"),VersionedSkillRepository.Integrity.VERIFIED);
            var catalog=new CapabilityResolver.CandidateSource(){
                public VersionedSkillRepository.Page page(CapabilityId id,String after,int size){return new VersionedSkillRepository.Page(List.of(incompatible.get()?new VersionedSkillRepository.Candidate(METHOD,AdmissionStatus.ADMITTED,
                        new Compatibility(METHOD,CompatibilityStatus.INCOMPATIBLE,List.of(Reason.ARTIFACT_INCOMPATIBLE),"minecraft-26.3"),VersionedSkillRepository.Integrity.VERIFIED):candidate),"",true,1);}
                public Optional<ArtifactDescriptor> descriptor(ArtifactRef ref){return Optional.of(new ArtifactDescriptor(ref,1,CropDelivery.SPEC.parameters(),Type.INT,CropDelivery.SPEC.effects(),List.of(),List.of()));}
                public long revision(){return 1;}
            };
            var resolver=new CapabilityResolver.Engine(c->Optional.of(CropDelivery.SPEC),GatewayPrimitives.instance(),catalog,null,CapabilityResolver.cropDeliverySupport(),
                    (a,c)->c.equals(f.f.scene.owner),f.access,(a,e,c)->true,(r,m,o)->null,()->0,CapabilityResolver.Limits.defaults());
            var area=((AreaValue)request.request().arguments().get("source")).value();
            var observed=new ObservationSnapshot(request.observation(),ObservationStatus.PRESENT,"source:"+UUID.nameUUIDFromBytes(area.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8)),0,9,Map.of("mature_wheat",2L,"unknown_cells",0L));
            var decision=resolver.resolve(request,observed);assertEquals(ResolutionStatus.BLOCKED,decision.routing().status());assertEquals(Reason.KNOWLEDGE_REQUIRED,decision.routing().reason());
            var job=f.start();var allowed=resolver.withEligibility(f.access.policyForJob(job.id())).resolve(request,observed);assertEquals(ResolutionStatus.RESOLVED,allowed.routing().status());
            incompatible.set(true);f.methods.available.put(METHOD,Reason.ARTIFACT_INCOMPATIBLE);
            assertEquals(ResolutionStatus.INCOMPATIBLE,resolver.resolve(request,observed).routing().status());
        }
    }
    @Test void learnedRootAllowsOnlyItsPinnedNestedClosureWithoutMakingChildrenIndependentKnowledge()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));f.finish(job);
            var child=new ArtifactRef(new CapabilityId("cognitivecraft:harvest_step",1),"c".repeat(64));f.methods.available.put(child,null);f.methods.closures.put(METHOD,List.of(METHOD,child));
            var request=new ValidatedRequest(JobLifecycleStoreTest.request(f.learner,2),f.f.scene.owner,JobLifecycleStoreTest.observation());
            assertFalse(f.access.mayUse(f.learner,child,f.f.scene.owner));
            assertTrue(f.access.mayUseInRun(request,new RunCorrelation(UUID.randomUUID(),METHOD,null),child));
            assertFalse(f.access.mayUseInRun(request,new RunCorrelation(UUID.randomUUID(),NEXT,null),child));
        }
    }
    @Test void explicitlySharedPracticePublishesForeignLearnerGrantWithVerifiedTeacherProvenance()throws Exception{
        try(var f=new Fixture(temp)){
            var old=f.f.citizens.get();f.f.citizens.set(new CitizenRegistry.Snapshot(old.worldId(),old.revision()+1,
                    old.citizens().stream().map(c->c.actor().equals(f.learner)?new CitizenRegistry.Citizen(c.actor(),f.f.scene.foreign,null,c.availability()):c).toList(),null));f.observe(true);
            f.access.close();f.access=f.open(Limits.defaults(),(t,l,m)->t.owner().equals(f.f.scene.owner)&&l.owner().equals(f.f.scene.foreign),List.of(),p->{});
            assertEquals(Code.APPLIED,f.access.requirePersonalLearning(f.learner,f.f.scene.foreign,()->false).code());
            var jobs=new JobLifecycleStore(f.f.scene.memory.state,f.f.scene.memory,JobLifecycleStore.privateJobs((a,c)->f.f.citizens.get().citizens().stream().anyMatch(v->v.actor().equals(a)&&v.owner().equals(c))),
                    c->{},c->Optional.of(CropDelivery.SPEC),JobLifecycleStoreTest.environment(),f.f.scene.clock,Jobs.Settings.defaults(),false);
            UUID id=UUID.randomUUID();assertTrue(jobs.create(id,id,JobLifecycleStoreTest.request(f.learner,2),f.f.scene.foreign,JobLifecycleStoreTest.observation(),JobLifecycleStoreTest.limits(11000),List.of()).accepted());jobs.tick();
            f.source.observe(f.f.citizens.get(),f.f.scene.memory.state,Set.of(new Pair(f.teacher,f.learner)));
            assertEquals(Code.APPLIED,f.access.startApprenticeship(id,f.teacher,METHOD,f.f.scene.foreign,()->false).code());
            var job=jobs.query(id,f.f.scene.foreign);assertTrue(jobs.assign(id,job.guard(),UUID.randomUUID(),f.learner,METHOD,List.of(METHOD),job.allowance(),f.f.scene.foreign).accepted());jobs.tick();job=jobs.query(id,f.f.scene.foreign);
            var attempt=job.current();var proof=new Execution(ExecutionStatus.SUCCEEDED,null,2,new EvidenceRef(attempt.id().toString(),"crop-delivery:1",f.f.scene.foreign.scope().domainId().toString()));
            assertTrue(jobs.recordExecutionResult(id,job.guard(),new Jobs.Report(attempt.id(),attempt.generation(),2,Map.of(Budgets.Kind.CALLS,1L),JobLifecycleStoreTest.receipts(attempt,2),proof),f.f.scene.foreign).accepted());jobs.tick();job=jobs.query(id,f.f.scene.foreign);
            f.source.observe(f.f.citizens.get(),f.f.scene.memory.state,Set.of(new Pair(f.teacher,f.learner)));assertEquals(Accomplishments.Code.APPLIED,AccomplishmentLedgerTest.record(f.ledger,job).code());
            assertEquals(Code.APPLIED,f.access.recordLearningOutcome(id,f.f.scene.foreign,()->false).code());var grant=f.access.grants(f.learner,f.f.scene.foreign,1).getFirst();
            assertEquals(f.f.scene.owner,grant.teacher().owner());assertEquals(f.f.scene.foreign,grant.learner().owner());
            assertTrue(f.access.mayUse(f.learner,METHOD,f.f.scene.foreign));assertFalse(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));
        }
    }
    @ParameterizedTest @ValueSource(ints={0,1,2,3,4})
    void everyConfiguredLimitRejectsNegativeAndOneOverItsHardMaximum(int field){
        int[] maxima={512,64,8,1048576,8192};int[] values=maxima.clone();values[field]=-1;
        assertThrows(IllegalArgumentException.class,()->new Limits(values[0],values[1],values[2],values[3],values[4]));values[field]=maxima[field]+1;
        assertThrows(IllegalArgumentException.class,()->new Limits(values[0],values[1],values[2],values[3],values[4]));
        assertDoesNotThrow(()->new Limits(maxima[0],maxima[1],maxima[2],maxima[3],maxima[4]));
    }

    @Test void maximumMigrationReferenceRowsRemainWithinPerRecordParserCaps()throws Exception{
        try(var f=new Fixture(temp)){
            var personal=new ArrayList<Enrollment>();var methods=new ArrayList<ArtifactRef>();
            for(int n=0;n<64;n++)personal.add(new Enrollment(new ActorRef(new UUID(3,n),new UUID(4,n),"minecraft:"+"d".repeat(63)),f.f.scene.owner));
            for(int n=0;n<128;n++)methods.add(new ArtifactRef(CropDelivery.ID,String.format("%064x",n)));
            var state=new Snapshot(f.f.scene.world,1,true,List.of(),methods,personal,List.of(),List.of());
            var encoded=KnowledgeAccessCodec.encode(state);assertEquals(state,KnowledgeAccessCodec.decode(encoded,f.f.scene.world));
            assertTrue(encoded.length<1048576);assertEquals(193,new String(encoded,java.nio.charset.StandardCharsets.UTF_8).lines().count()-1);
        }
    }

    @Test void schemaOneDraftEmbeddedMigrationReaderPreservesExactAccessReferences()throws Exception{
        try(var f=new Fixture(temp)){
            var state=f.access.snapshot();var value=Map.of("migrated",state.migrated(),"citizens",state.legacyCitizens(),"methods",state.legacyMethods(),"personal",state.personalCitizens());
            String payload=StrictJson.canonical(Map.of("kind","migration","value",StrictJson.object(new com.google.gson.Gson().toJson(value))))+"\n";
            String header=StrictJson.canonical(Map.of("schema",1L,"world",state.world().toString(),"revision",state.revision(),"records",1L,
                    "sha256",KnowledgeAccessCodec.sha(payload.getBytes(java.nio.charset.StandardCharsets.UTF_8))));
            assertEquals(state,KnowledgeAccessCodec.decode((header+"\n"+payload).getBytes(java.nio.charset.StandardCharsets.UTF_8),state.world()));
        }
    }

    @Test void firstVerifiedAcquisitionInAFreshWorldPreservesOrdinarySharedUseButNotPersonalOrFutureRevisionAccess()throws Exception{
        try(var f=new Fixture(temp)){
            f.methods.available.clear();Path fresh=temp.resolve("fresh-shared-world");
            try(var access=KnowledgeAccessStore.open(fresh,f.f.scene.world,f.source,f.methods,f.f.scene.clock,new RetentionRoots())){
                var ordinary=JobLifecycleStoreTest.actor();var personal=JobLifecycleStoreTest.actor();f.enroll(ordinary,f.f.scene.owner);f.enroll(personal,f.f.scene.owner);f.observe(true);
                assertEquals(Code.APPLIED,access.requirePersonalLearning(personal,f.f.scene.owner,()->false).code());
                f.methods.available.put(METHOD,null);var job=f.f.scene.memory.state.jobs().getFirst();
                assertEquals(Code.APPLIED,access.recordAcquisition(job.id(),()->false).code());
                assertTrue(access.mayUse(ordinary,METHOD,f.f.scene.owner));assertFalse(access.mayUse(personal,METHOD,f.f.scene.owner));
                f.methods.available.put(NEXT,null);assertFalse(access.mayUse(ordinary,NEXT,f.f.scene.owner));
                assertEquals(List.of(METHOD),access.snapshot().legacyMethods());assertEquals(Code.DUPLICATE,access.recordAcquisition(job.id(),()->false).code());
            }
            try(var reopened=KnowledgeAccessStore.open(fresh,f.f.scene.world,f.source,f.methods,f.f.scene.clock,new RetentionRoots())){
                assertEquals(List.of(METHOD),reopened.snapshot().legacyMethods());assertFalse(reopened.mayUse(f.learner,NEXT,f.f.scene.owner));
            }
        }
    }

    private static Jobs.Job resourceJob(Jobs.Job original,ArtifactRef method,boolean complete){
        var a=original.current();var args=new HashMap<String,Value>(OakLogTestSupport.bound(2).request().arguments());
        args.put("actor",new ActorValue(a.worker()));
        var bound=new ValidatedRequest(new CapabilityRequest(method.capability(),args),original.origin(),a.bound().observation());
        var run=a.executions().getFirst().runId();var rows=OakLogTestSupport.chain(bound,run,2);
        if(!complete)rows=rows.subList(0,2);
        var attempt=new Jobs.Attempt(a.id(),a.generation(),a.worker(),bound,a.allowance(),
                List.of(new Jobs.ExecutionReference(run,method,List.of(method))),a.usage(),List.of(),a.effects(),a.credited(),a.terminal(),a.uncertain(),a.cancellationDeliveries(),rows);
        return new Jobs.Job(original.id(),original.submissionId(),original.revision(),bound,null,List.of(),List.of(),
                original.state(),original.reason(),original.cancellationOutcome(),original.allowance(),original.usage(),original.generation(),List.of(attempt),original.events());
    }
    @Test void sharedResourceReuseCannotBecomeAPersonalGrantWhenReconciledAfterOptOut() throws Exception {
        var f = new AccomplishmentLedgerTest.Fixture();
        var worker = f.scene.actor;
        var owner = f.scene.owner;
        var method = new ArtifactRef(OakLogDelivery.ID, "c".repeat(64));
        var methods = new Methods();
        methods.available.put(method, null);
        f.registry(); // Migrate the shared catalog before the new citizen enrolls.
        var source = new KnowledgeAccessSource(f.override::get, f.citizens::get, () -> null);
        try (var access = KnowledgeAccessStore.open(temp, f.scene.world, source, methods, f.scene.clock, f.roots);
             var service = new KnowledgeAccessService(access)) {
            f.registry(worker);
            assertTrue(access.mayUse(worker, method, owner));
            var job = resourceJob(f.successful(2), method, true);
            var jobs = new Jobs.Snapshot(f.scene.world, 10, List.of(job), List.of());
            f.override.set(jobs);
            assertEquals(Code.DUPLICATE, access.recordAcquisition(job.id(), () -> false).code());
            assertEquals(Code.APPLIED, access.requirePersonalLearning(worker, owner, () -> false).code());
            var revoked = access.snapshot();
            assertFalse(access.mayUse(worker, method, owner));
            service.maintain(jobs, Runnable::run);
            service.maintain(jobs, Runnable::run);
            assertEquals(Code.DUPLICATE, service.last());
            assertEquals(revoked, access.snapshot());
            assertFalse(access.mayUse(worker, method, owner));
            assertFalse(access.knownMethods(owner).contains(method));
        }
        try (var restored = KnowledgeAccessStore.open(temp, f.scene.world, source, methods, f.scene.clock, f.roots)) {
            assertEquals(Code.DUPLICATE, restored.recordAcquisition(f.override.get().jobs().getFirst().id(), () -> false).code());
            assertFalse(restored.mayUse(worker, method, owner));
        }
    }

    @Test void resourceAcquisitionUsesAcknowledgedReceiptFamilyAndRetainsPersonalAndRevisionBoundaries()throws Exception{
        try(var f=new Fixture(temp)){
            f.methods.available.clear();var method=new ArtifactRef(OakLogDelivery.ID,"c".repeat(64));
            var next=new ArtifactRef(OakLogDelivery.ID,"d".repeat(64));
            var fresh=temp.resolve("resource-shared-world");
            try(var access=KnowledgeAccessStore.open(fresh,f.f.scene.world,f.source,f.methods,f.f.scene.clock,new RetentionRoots())){
                var ordinary=JobLifecycleStoreTest.actor();var personal=JobLifecycleStoreTest.actor();
                f.enroll(ordinary,f.f.scene.owner);f.enroll(personal,f.f.scene.owner);f.observe(true);
                assertEquals(Code.APPLIED,access.requirePersonalLearning(personal,f.f.scene.owner,()->false).code());
                f.methods.available.put(method,null);
                var original=f.f.scene.memory.state.jobs().getFirst();
                var forged=resourceJob(original,method,false);
                f.f.override.set(new Jobs.Snapshot(f.f.scene.world,10,List.of(forged),List.of()));
                assertEquals(Code.INVALID,access.recordAcquisition(forged.id(),()->false).code());
                assertTrue(access.snapshot().grants().isEmpty());assertFalse(access.mayUse(ordinary,method,f.f.scene.owner));
                var job=resourceJob(original,method,true);
                var jobs=new Jobs.Snapshot(f.f.scene.world,11,List.of(job),List.of());f.f.override.set(jobs);
                var service=new KnowledgeAccessService(access);service.maintain(jobs,Runnable::run);service.maintain(jobs,Runnable::run);
                assertTrue(access.mayUse(ordinary,method,f.f.scene.owner));assertFalse(access.mayUse(personal,method,f.f.scene.owner));
                assertFalse(access.mayUse(ordinary,method,f.f.scene.foreign));
                f.methods.available.put(next,null);assertFalse(access.mayUse(ordinary,next,f.f.scene.owner));
                assertEquals(List.of(method),access.snapshot().legacyMethods());service.close();
            }
            try(var reopened=KnowledgeAccessStore.open(fresh,f.f.scene.world,f.source,f.methods,f.f.scene.clock,new RetentionRoots())){
                assertEquals(List.of(method),reopened.snapshot().legacyMethods());assertFalse(reopened.mayUse(f.teacher,next,f.f.scene.owner));
            }
        }
    }

    @Test void compatibleVersionMigrationAtGrantCapacityReturnsTypedLimitAndPreservesKnownAccess()throws Exception{
        try(var f=new Fixture(temp)){
            var job=f.complete(f.assign(f.start()));assertEquals(Code.APPLIED,f.finish(job).code());f.methods.available.put(NEXT,null);
            f.access.close();f.access=f.open(new Limits(1,64,8,1048576,8192),(t,l,m)->false,List.of(new VersionTransfer(METHOD,NEXT,"compatible-v2")),p->{});
            var before=f.access.snapshot();assertEquals(Code.LIMIT,f.access.migrateMethod(f.learner,METHOD,NEXT,f.f.scene.owner,()->false).code());
            assertEquals(before,f.access.snapshot());assertTrue(f.access.mayUse(f.learner,METHOD,f.f.scene.owner));assertFalse(f.access.mayUse(f.learner,NEXT,f.f.scene.owner));
        }
    }

}
