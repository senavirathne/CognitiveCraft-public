package dev.aivillages.core.kernel;

import java.util.*;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.Contracts.*;
import static org.junit.jupiter.api.Assertions.*;

/** A player requests one exact material. A familiar-looking neighbor cannot pay that order. */
class LogFamilyTest {
    private static final CapabilityId LOGS = new CapabilityId("cognitivecraft:deliver_logs", 1);
    private static final ResourceDelivery.ItemIdentity REQUESTED =
            new ResourceDelivery.ItemIdentity("minecraft:spruce_log", "default");

    private static String stored(String material) {
        String oak = RequestCodec.encode(OakLogTestSupport.bound(1).request());
        return oak.replace(OakLogDelivery.ID.name(), LOGS.name())
                .replace("\"arguments\":{", "\"arguments\":{\"material\":{\"type\":\"LOG_MATERIAL\",\"item\":\"" + material + "\"},");
    }

    @Test void bindingIsRequiredAndOnlyDecodedForAnAlreadyBoundRequest() {
        String text = stored(REQUESTED.id());
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decode(text));
        var q = assertInstanceOf(RequestCodec.Valid.class, RequestCodec.decodeStored(text)).request();
        assertEquals(LOGS, q.capability());
        assertEquals(q, assertInstanceOf(RequestCodec.Valid.class, RequestCodec.decodeStored(RequestCodec.encode(q))).request());
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decodeStored(text.replace(LOGS.name(), OakLogDelivery.ID.name())));
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decodeStored(stored("#minecraft:logs")));
        assertInstanceOf(RequestCodec.Invalid.class, RequestCodec.decodeStored(
                RequestCodec.encode(OakLogTestSupport.bound(1).request()).replace(OakLogDelivery.ID.name(),LOGS.name())));
    }

    @Test void onlyTheSameNativeDropsCanReachTheDestinationOnce() {
        var original = OakLogTestSupport.bound(1);
        var q = assertInstanceOf(RequestCodec.Valid.class, RequestCodec.decodeStored(stored(REQUESTED.id()))).request();
        var bound = new ValidatedRequest(q, original.context(), original.observation());
        var id = UUID.randomUUID();
        var neighbor = OakLogTestSupport.chain(bound,id,1);
        var chain = neighbor.stream().map(r -> OakLogTestSupport.changed(r,r.receiptId(),r.origin(),REQUESTED,1)).toList();
        assertEquals(0, ResourceDelivery.quantity(bound,id,chain.subList(0,2)));
        assertEquals(1, ResourceDelivery.quantity(bound,id,chain));
        assertTrue(ResourceDelivery.completed(bound,id,List.of(),chain));
        assertFalse(ResourceDelivery.completed(bound,id,List.of(),chain.subList(0,2)));
        assertFalse(ResourceDelivery.completed(bound,id,List.of(),neighbor));
        assertFalse(OakLogDelivery.completed(bound,id,chain));
        assertEquals(1, ResourceDelivery.quantity(bound,id,java.util.stream.Stream.concat(chain.stream(),chain.stream()).toList()));
        assertThrows(IllegalArgumentException.class, () -> ResourceDelivery.quantity(bound,id,neighbor));
        assertThrows(IllegalArgumentException.class, () -> ResourceDelivery.quantity(original,id,chain));
        var r = chain.get(1);
        var foreign = new ResourceDelivery.Receipt(r.receiptId(),r.origin(),r.runId(),r.operationId(),r.batchId(),r.actor(),
                r.source(),r.destination(),r.item(),r.stage(),1,r.sourceBlock(),List.of(UUID.randomUUID()));
        assertThrows(IllegalArgumentException.class, () -> ResourceDelivery.quantity(bound,id,List.of(chain.get(0),foreign,chain.get(2))));
    }

    @Test void oldMethodsKeepTheirOwnSignatures() {
        var spec = PlanningGoals.catalog().find(LOGS).orElseThrow();
        assertEquals(Completion.ATTRIBUTABLE_RESOURCE_DELIVERY, spec.completion());
        assertEquals(5, spec.parameters().size());
        var shared = LogAcquisition.operations(LOGS);
        assertEquals(6, shared.size());
        for (var old : List.of(OakLogDelivery.ID,BirchLogDelivery.ID)) {
            for (var op : shared) {
                assertTrue(LogAcquisition.permits(LOGS,op));
                assertEquals(op == GatewayPrimitives.Operation.MOVE_TO_DESTINATION,LogAcquisition.permits(old,op));
            }
            for (var op : LogAcquisition.operations(old))
                assertEquals(op == GatewayPrimitives.Operation.MOVE_TO_DESTINATION,LogAcquisition.permits(LOGS,op));
        }
    }

    @Test void familyClaimConflictsWithAnOldBlockClaimButCannotWidenItsStoredVocabulary() {
        var q = assertInstanceOf(RequestCodec.Valid.class, RequestCodec.decodeStored(stored(REQUESTED.id()))).request();
        var area = ((AreaValue)q.arguments().get("source")).value();
        var world = UUID.randomUUID();
        var source = LogAcquisition.blocks(world,q,area);
        var oak = LogAcquisition.blocks(world,OakLogDelivery.ID,area);
        assertTrue(source.logBlocks());
        assertNotEquals(oak.slot(),source.slot());
        assertThrows(IllegalArgumentException.class,()->new ResourceLeases.Resource(world,oak.kind(),area,REQUESTED.id(),oak.slot()));
        assertTrue(ResourceLeaseService.conflicts(oak,source));
        assertTrue(ResourceLeaseService.conflicts(source,oak));
        assertTrue(ResourceLeaseService.conflicts(source,source));
    }

    @Test void theSameObservedAreaCannotProveADifferentMaterial() {
        var q = assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(stored(REQUESTED.id()))).request();
        var other = assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(stored(ResourceDelivery.OAK_LOG.id()))).request();
        assertEquals(ResourceDelivery.sourceArea(q),ResourceDelivery.sourceArea(other));
        assertNotEquals(ResourceDelivery.sourceIdentity(q),ResourceDelivery.sourceIdentity(other));
        assertEquals(ResourceDelivery.sourceIdentity(q),ResourceDelivery.sourceIdentity(
                assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(RequestCodec.encode(q))).request()));
    }

    @Test void materialBindingSurvivesCompilationAndEachPhysicalStep() {
        var compiler=new SkillCompiler(PlanningGoals.catalog(), GatewayPrimitives.instance(), ref->Optional.empty());
        var ir=OakLogTestSupport.program().replace(OakLogDelivery.ID.name(), LOGS.name());
        for(var op:LogAcquisition.operations(LOGS)) {
            ir=ir.replace(op.shared().signature().id(),op.signature().id())
                    .replace(op.shared().signature().fingerprint(),op.signature().fingerprint());
        }
        var compiled=assertInstanceOf(SkillCompiler.Success.class,compiler.compile(ir));
        assertEquals(LOGS,compiled.skill().artifact().descriptor().ref().capability());
        var original=OakLogTestSupport.bound(1);
        var q=assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(stored(REQUESTED.id()))).request();
        var bound=new ValidatedRequest(q,original.context(),original.observation());
        var world=new OakLogTestSupport.World(1,5,9);
        var clock=OakLogTestSupport.CLOCK;
        var gateway=new SurvivalGateway(world,(a,e,c)->c.equals(bound.context()),
                new SurvivalGateway.Limits(1,64,64,16,256,1,200,32),clock);
        var budget=new Budgets.Ledger(OakLogDelivery.executionLimits(clock.millis()).total(),clock);
        var run=new RunCorrelation(UUID.randomUUID(),compiled.skill().artifact().descriptor().ref(),null);
        var receipts=new ArrayList<ResourceDelivery.Receipt>();
        for(var op:LogAcquisition.operations(LOGS)) {
            var args=new HashMap<String,Value>();
            for(var p:op.signature().parameters()) args.put(p.name(),q.arguments().get(p.name()));
            world.tick++;
            var handle=gateway.start(bound,run,op.requirement(),args,budget);
            var result=gateway.poll(handle);
            for(int n=0;!result.terminal() && n<210;n++) {
                world.tick++;
                result=gateway.poll(handle);
            }
            assertTrue(result.terminal(),op.name());
            assertNull(result.reason(),op.name());
            receipts.addAll(result.resourceReceipts());
        }
        assertTrue(ResourceDelivery.completed(bound,run.runId(),List.of(),receipts));
        assertTrue(receipts.stream().allMatch(r->r.item().equals(REQUESTED)));
        assertEquals(5,world.actorLogs);
        assertEquals(10,world.chestLogs);
    }

    private static Jobs.Job afterContest(Jobs.State state, boolean uncertain, int effects, Jobs.State cancelled,
                                         boolean foreignExecution) {
        var old=OakLogTestSupport.bound(1);
        var q=assertInstanceOf(RequestCodec.Valid.class,RequestCodec.decodeStored(stored(REQUESTED.id()))).request();
        var bound=new ValidatedRequest(q,old.context(),old.observation());
        var cap=OakLogDelivery.executionLimits(1000L).total();
        var missing=Outcomes.Reason.RESOURCE_MISSING;
        var end=new Outcomes.Execution(Outcomes.ExecutionStatus.BLOCKED,missing,effects,null);
        var id=UUID.randomUUID();
        var ref=new ArtifactRef(LOGS,"b".repeat(64));
        var execution=new Jobs.ExecutionReference(foreignExecution?UUID.randomUUID():id,ref,List.of(ref));
        var attempt=new Jobs.Attempt(id,1,OakLogTestSupport.ACTOR,bound,cap,List.of(execution),
                Map.of(Budgets.Kind.INSTRUCTIONS,27L),List.of(),effects,0,end,uncertain,0);
        return new Jobs.Job(UUID.randomUUID(),id,3,bound,null,List.of(),List.of(),state,
                state==Jobs.State.READY?null:missing,cancelled,cap,attempt.usage(),1,List.of(attempt),List.of(),null,null);
    }

    @Test void waitingAndPublishedReadinessCanRecheckOnlyACleanClosedAttempt() {
        for (var state : List.of(Jobs.State.WAITING,Jobs.State.READY)) {
            assertTrue(LogAcquisition.canReconsider(afterContest(state,false,0,null,false)));
            assertFalse(LogAcquisition.canReconsider(afterContest(state,true,0,null,false)));
            assertFalse(LogAcquisition.canReconsider(afterContest(state,false,1,null,false)));
            assertFalse(LogAcquisition.canReconsider(afterContest(state,false,0,Jobs.State.CANCELLED,false)));
            assertFalse(LogAcquisition.canReconsider(afterContest(state,false,0,null,true)));
        }
        assertFalse(LogAcquisition.canReconsider(afterContest(Jobs.State.FAILED,false,0,null,false)));
    }
}
