package dev.aivillages.core.kernel.runtime.evidence;

import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.LogAcquisition;
import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.ResourceDelivery;
import dev.aivillages.core.kernel.StrictJson;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import java.util.function.Consumer;
import java.util.regex.Pattern;

/** Bounded deposit data and pure classification. Data constructors grant no native authority. */
public final class NativeDeposit {
    public static final int SCHEMA=1, MAX_ENTRIES=64, MAX_RECORD_BYTES=32_768;
    private static final Pattern IDENTIFIER=Pattern.compile("[a-z0-9_.-]+:[a-z0-9_/.-]+");
    private static final Pattern DIMENSION=Pattern.compile("[a-z0-9_.-]+:[a-z0-9_/.-]{1,96}");
    private static final Pattern SHA256=Pattern.compile("[0-9a-f]{64}");
    private NativeDeposit() { }
    /** Link the immutable snapshot schema during service setup, before an effect is admitted. */
    public static void initializeParticipantSchema() {
        initializeSchemas(Participant.class);
    }
    public static void initializeCaptureSchema() {
        initializeParticipantSchema();
        initializeSchemas(Slot.class,Claim.class,Conditions.class,Key.class,Intent.class,
                ResourceReceiptPrefix.class,NativeJoinedDeposit.Prefix.class);
    }
    static void initializeSchemas(Class<?>... types) {
        for(Class<?> type:types) {
            try{Class.forName(type.getName(),true,type.getClassLoader());}
            catch(ClassNotFoundException impossible){throw new IllegalStateException("Compiled native evidence schema unavailable",impossible);}
        }
    }
    public enum Kind { ACTOR, CHEST, BARREL }
    public enum MarkerPhase { PREPARED, MUTATING, RESULT }
    public enum Live { NO_EFFECT, COMPLETE, PARTIAL, UNRECEIPTED_EFFECT }
    public enum Reconciliation { WAIT_WORLD, UNPROVEN, PREPARED_NO_EFFECT, SAVED_COMPLETE,
        SAVED_NO_EFFECT, TORN_PARTICIPANTS, JOURNAL_AHEAD_OF_PARTICIPANTS, PARTIAL_UNRESOLVED }

    public static String chestAddress(int x,int y,int z) {
        return new StringBuilder(32).append(x).append(',').append(y).append(',').append(z).toString();
    }

    public record Key(UUID world,UUID root,UUID step,UUID attempt,long generation,int ordinal) {
        public Key {
            Objects.requireNonNull(world);Objects.requireNonNull(root);Objects.requireNonNull(step);Objects.requireNonNull(attempt);
            if(generation<1 || ordinal<1 || ordinal>64)throw new IllegalArgumentException("Deposit effect identity");
        }
        public String token(){return NativeDigests.memo(this, () -> sha(StrictJson.canonical(key(this))));}
    }
    /** Only unchanged default-component stacks are in this first native envelope. */
    public record Slot(String item,int count) {
        public Slot {
            if(item==null || item.length()>128 || !IDENTIFIER.matcher(item).matches() || count<0 || count>64
                    || (count==0)!=item.equals("minecraft:air"))throw new IllegalArgumentException("Deposit slot/components envelope");
        }
    }
    public record Participant(Kind kind,String dimension,String address,UUID incarnation,long revision,List<Slot> slots) {
        public Participant {
            Objects.requireNonNull(kind);Objects.requireNonNull(incarnation);slots=List.copyOf(slots);
            if(dimension==null || dimension.length()>128 || !IDENTIFIER.matcher(dimension).matches()
                    || address==null || address.length()>96 || revision<0 || slots.isEmpty() || slots.size()>(kind==Kind.ACTOR?8:27))
                throw new IllegalArgumentException("Deposit participant envelope");
            if(kind==Kind.ACTOR)uuid(address);
            else {
                int first=address.indexOf(','),second=address.indexOf(',',first+1);
                if(first<0 || second<0)throw new IllegalArgumentException("Single chest address");
                int x=Integer.parseInt(address,0,first,10),y=Integer.parseInt(address,first+1,second,10),z=Integer.parseInt(address,second+1,address.length(),10);
                if(!address.equals(chestAddress(x,y,z)))throw new IllegalArgumentException("Canonical chest address");
                requireDimension(dimension);
            }
        }
        public boolean sameIdentity(Participant other) {
            return other!=null && kind==other.kind && dimension.equals(other.dimension) && address.equals(other.address)
                    && incarnation.equals(other.incarnation);
        }
    }
    public record Claim(UUID id,UUID epoch,UUID group,long generation) {
        public Claim {Objects.requireNonNull(id);Objects.requireNonNull(epoch);Objects.requireNonNull(group);if(generation<1)throw new IllegalArgumentException("Deposit claim generation");}
    }
    public record Conditions(UUID citizen,long jobRevision,long deadlineEpochMillis,long actionDeadlineEpochMillis,long effectsRemaining,long observedTick,
                             int maximumReachMilli,int observedReachMilli,List<Claim> claims,Map<Budgets.Kind,Long> usage) {
        public Conditions {
            Objects.requireNonNull(citizen);claims=List.copyOf(claims);usage=Map.copyOf(usage);
            if(claims.isEmpty() || claims.size()>4)throw new IllegalArgumentException("Deposit authority/reach/claim envelope");
            boolean claimGroupValid=true,usageValid=true;
            for(int n=0;n<claims.size();n++) {
                if(!claims.get(n).group.equals(claims.getFirst().group))claimGroupValid=false;
                for(int prior=0;prior<n;prior++)if(claims.get(n).id.equals(claims.get(prior).id))claimGroupValid=false;
            }
            for(long value:usage.values())if(value<0)usageValid=false;
            if(jobRevision<0 || deadlineEpochMillis<0 || actionDeadlineEpochMillis<0 || actionDeadlineEpochMillis>deadlineEpochMillis || effectsRemaining<1 || effectsRemaining>4096 || observedTick<0
                    || maximumReachMilli!=2500 || observedReachMilli<0 || observedReachMilli>maximumReachMilli
                    || !claimGroupValid || !usageValid
                    || usage.getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L)>Long.MAX_VALUE-effectsRemaining)throw new IllegalArgumentException("Deposit authority/reach/claim envelope");
        }
    }
    public record Intent(Key key,TrustedContext origin,UUID run,UUID operation,Participant actor,Participant chest,
                         String item,int actorSlot,int chestSlot,int capacity,Conditions conditions,ResourceReceiptPrefix receiptPrefix,NativeJoinedDeposit.Prefix pickupPrefix) {
        public Intent(Key key,TrustedContext origin,UUID run,UUID operation,Participant actor,Participant chest,
                      String item,int actorSlot,int chestSlot,int capacity,Conditions conditions,ResourceReceiptPrefix receiptPrefix) {
            this(key,origin,run,operation,actor,chest,item,actorSlot,chestSlot,capacity,conditions,receiptPrefix,null);
        }
        public Intent(Key key,TrustedContext origin,UUID run,UUID operation,Participant actor,Participant chest,
                      String item,int actorSlot,int chestSlot,int capacity,Conditions conditions) {
            this(key,origin,run,operation,actor,chest,item,actorSlot,chestSlot,capacity,conditions,null);
        }
        public Intent {
            Objects.requireNonNull(key);Objects.requireNonNull(origin);Objects.requireNonNull(run);Objects.requireNonNull(operation);
            Objects.requireNonNull(actor);Objects.requireNonNull(chest);Objects.requireNonNull(conditions);
            if(!key.world.equals(origin.scope().worldId()) || actor.kind!=Kind.ACTOR || chest.kind==Kind.ACTOR
                    || chest.kind==Kind.BARREL && pickupPrefix==null
                    || !actor.dimension.equals(chest.dimension) || !LogAcquisition.itemKey(item)
                    || actorSlot<0 || actorSlot>=actor.slots.size() || chestSlot<0 || chestSlot>=chest.slots.size()
                    || capacity<1 || capacity>64)throw new IllegalArgumentException("Deposit intent binding");
            Slot from=actor.slots.get(actorSlot),to=chest.slots.get(chestSlot);
            if(!from.item.equals(item) || from.count<1 || to.count>=capacity || to.count!=0 && !to.item.equals(item))
                throw new IllegalArgumentException("Deposit precondition");
        }
        public String digest(){return NativeDigests.memo(this, () -> sha(StrictJson.canonical(intent(this))));}
    }
    public record Result(String intent,Live live,Participant actor,Participant chest,String failure,ResourceDelivery.Receipt receipt,Map<Budgets.Kind,Long> usage) {
        public Result(String intent,Live live,Participant actor,Participant chest,String failure){this(intent,live,actor,chest,failure,null,Map.of());}
        public Result {
            hash(intent);Objects.requireNonNull(live);Objects.requireNonNull(actor);Objects.requireNonNull(chest);usage=Map.copyOf(usage);
            if(actor.kind!=Kind.ACTOR || chest.kind==Kind.ACTOR || failure==null || failure.length()>256 || usage.values().stream().anyMatch(n->n<0)
                    || live==Live.COMPLETE && receipt==null || (live==Live.NO_EFFECT || live==Live.UNRECEIPTED_EFFECT) && receipt!=null)
                throw new IllegalArgumentException("Deposit observed result");
            if(receipt!=null)DepositReceiptCodec.encode(receipt);
        }
        public String digest(){return NativeDigests.memo(this, () -> sha(StrictJson.canonical(result(this))));}
    }
    public record Verification(Reconciliation outcome,Participant actor,Participant chest,Marker actorMarker,Marker chestMarker,UUID process,long observedAt,NativePickup.Observation lineage) {
        public Verification(Reconciliation outcome,Participant actor,Participant chest,Marker actorMarker,Marker chestMarker,UUID process,long observedAt) {
            this(outcome,actor,chest,actorMarker,chestMarker,process,observedAt,null);
        }
        public Verification {
            Objects.requireNonNull(outcome);Objects.requireNonNull(actor);Objects.requireNonNull(chest);Objects.requireNonNull(actorMarker);Objects.requireNonNull(chestMarker);Objects.requireNonNull(process);
            if(observedAt<0 || !Set.of(Reconciliation.PREPARED_NO_EFFECT,Reconciliation.SAVED_COMPLETE,Reconciliation.SAVED_NO_EFFECT).contains(outcome))
                throw new IllegalArgumentException("Only complete saved evidence can close a deposit exclusion");
        }
    }
    public record Entry(Intent intent,Result result,Verification verification) {
        public Entry(Intent intent,Result result){this(intent,result,null);}
        public Entry {
            Objects.requireNonNull(intent);
            if(intent.pickupPrefix!=null)intent.pickupPrefix.matches(intent);
            if(intent.receiptPrefix!=null) {
                intent.receiptPrefix.matches(intent);
                if(result!=null)intent.receiptPrefix.result(result.receipt);
            }
            if(result!=null && (!result.intent.equals(intent.digest()) || !intent.actor.sameIdentity(result.actor)
                    || !intent.chest.sameIdentity(result.chest) || result.actor.revision<intent.actor.revision
                    || result.chest.revision<intent.chest.revision
                    || !(result.live==delta(intent,result.actor,result.chest)
                            || result.live==Live.UNRECEIPTED_EFFECT && delta(intent,result.actor,result.chest)==Live.COMPLETE && result.receipt==null)))
                throw new IllegalArgumentException("Deposit result identity/delta");
            if(result!=null) {
                for(var before:intent.conditions.usage.entrySet())if(result.usage.getOrDefault(before.getKey(),0L)<before.getValue())throw new IllegalArgumentException("Deposit usage decreased");
                long committed=result.usage.getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L)-intent.conditions.usage.getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L);
                long attempted=result.usage.getOrDefault(Budgets.Kind.ATTEMPTED_EFFECTS,0L)-intent.conditions.usage.getOrDefault(Budgets.Kind.ATTEMPTED_EFFECTS,0L);
                if(committed<0 || committed>1 || result.live==Live.COMPLETE && committed!=1 || result.live==Live.NO_EFFECT && committed!=0)
                    throw new IllegalArgumentException("Deposit committed allowance");
                if(attempted<0 || attempted>1 || (result.live==Live.COMPLETE || result.live==Live.UNRECEIPTED_EFFECT) && attempted!=1)throw new IllegalArgumentException("Deposit attempted allowance");
                if(result.receipt!=null) {
                    var r=result.receipt;
                    if(!r.origin().equals(intent.origin) || !r.runId().equals(intent.run) || !r.operationId().equals(intent.operation)
                            || !r.actor().citizenId().equals(intent.conditions.citizen) || !r.actor().entityId().toString().equals(intent.actor.address)
                            || !r.actor().dimension().equals(intent.actor.dimension) || !r.destination().dimension().equals(intent.chest.dimension)
                            || !(r.destination().x()+","+r.destination().y()+","+r.destination().z()).equals(intent.chest.address) || !r.item().id().equals(intent.item))
                        throw new IllegalArgumentException("Actual gateway receipt changed its original intent binding");
                }
            }
            if(verification!=null && classify(new Entry(intent,result,null),new Witness(verification.actor,verification.actorMarker,true),
                    new Witness(verification.chest,verification.chestMarker,true),verification.lineage)!=verification.outcome)throw new IllegalArgumentException("Deposit verification does not prove its own outcome");
        }
        public String token(){return intent.key.token();}
    }
    /** Written with the participant's own native serialization; not a save acknowledgement. */
    public record Marker(String effect,String intent,MarkerPhase phase,String result) {
        public Marker {
            hash(effect);hash(intent);Objects.requireNonNull(phase);Objects.requireNonNull(result);
            if(phase==MarkerPhase.RESULT)hash(result);else if(!result.isEmpty())throw new IllegalArgumentException("Premature deposit result marker");
        }
    }
    public record Witness(Participant participant,Marker marker,boolean restoredFromNativeSave) {
        public Witness {Objects.requireNonNull(participant);}
    }
    public static Result observed(Intent intent,Participant actor,Participant chest,String failure,ResourceDelivery.Receipt receipt,Map<Budgets.Kind,Long> usage) {
        Live live=delta(intent,actor,chest);
        if(live==Live.COMPLETE && receipt==null)live=Live.UNRECEIPTED_EFFECT;
        return new Result(intent.digest(),live,actor,chest,failure,receipt,usage);
    }
    private static Live delta(Intent intent,Participant actor,Participant chest) {
        if(!intent.actor.sameIdentity(actor) || !intent.chest.sameIdentity(chest))throw new IllegalArgumentException("Participant replaced during deposit");
        if(intent.actor.equals(actor) && intent.chest.equals(chest))return Live.NO_EFFECT;
        var from=new ArrayList<>(intent.actor.slots);var to=new ArrayList<>(intent.chest.slots);
        int source=from.get(intent.actorSlot).count-1,target=to.get(intent.chestSlot).count+1;
        from.set(intent.actorSlot,new Slot(source==0?"minecraft:air":intent.item,source));to.set(intent.chestSlot,new Slot(intent.item,target));
        return actor.revision>intent.actor.revision && chest.revision>intent.chest.revision && actor.slots.equals(from) && chest.slots.equals(to)
                ?Live.COMPLETE:Live.PARTIAL;
    }
    public static Reconciliation classify(Entry entry,Witness actor,Witness chest) {
        if(entry.intent.pickupPrefix!=null)return Reconciliation.UNPROVEN;
        return classify(entry,actor,chest,null);
    }
    public static Reconciliation classify(Entry entry,Witness actor,Witness chest,NativePickup.Observation lineage) {
        return classify(entry,actor,chest,lineage,rule->{});
    }
    /** As {@link #classify(Entry,Witness,Witness,NativePickup.Observation)}; a verdict that is not a saved or prepared proof reports the one rule that decided it. */
    public static Reconciliation classify(Entry entry,Witness actor,Witness chest,NativePickup.Observation lineage,Consumer<String> rule) {
        var participants=classifyParticipants(entry,actor,chest,rule);
        if(entry.intent.pickupPrefix==null)return lineage==null?participants:refuse(rule,"deposit:unexpected-lineage",Reconciliation.UNPROVEN);
        if(participants!=Reconciliation.SAVED_COMPLETE && participants!=Reconciliation.SAVED_NO_EFFECT && participants!=Reconciliation.PREPARED_NO_EFFECT)return participants==Reconciliation.WAIT_WORLD?participants:Reconciliation.UNPROVEN;
        var joined=NativeJoinedDeposit.classify(entry,lineage,rule);
        if(joined==participants || joined==Reconciliation.WAIT_WORLD)return joined;
        boolean proof=joined==Reconciliation.SAVED_COMPLETE || joined==Reconciliation.SAVED_NO_EFFECT || joined==Reconciliation.PREPARED_NO_EFFECT;
        return proof?refuse(rule,"deposit:joined-disagrees",Reconciliation.UNPROVEN):Reconciliation.UNPROVEN;
    }
    /** Reports the rule that decided a verdict other than a proof, and returns the verdict. */
    static <V> V refuse(Consumer<String> rule,String name,V verdict){rule.accept(name);return verdict;}
    private static Reconciliation classifyParticipants(Entry entry,Witness actor,Witness chest,Consumer<String> rule) {
        if(actor==null || chest==null)return refuse(rule,"participants:not-loaded",Reconciliation.WAIT_WORLD);
        if(!actor.restoredFromNativeSave || !chest.restoredFromNativeSave)return refuse(rule,"participants:not-restored",Reconciliation.UNPROVEN);
        if(actor.marker==null || chest.marker==null)return refuse(rule,"participants:marker-missing",Reconciliation.UNPROVEN);
        if(!entry.intent.actor.sameIdentity(actor.participant) || !entry.intent.chest.sameIdentity(chest.participant))return refuse(rule,"participants:identity",Reconciliation.UNPROVEN);
        for(Marker marker:List.of(actor.marker,chest.marker))
            if(!marker.effect.equals(entry.token()) || !marker.intent.equals(entry.intent.digest()))return refuse(rule,"participants:marker",Reconciliation.UNPROVEN);
        boolean before=actor.marker.phase==MarkerPhase.PREPARED && chest.marker.phase==MarkerPhase.PREPARED
                && actor.participant.equals(entry.intent.actor) && chest.participant.equals(entry.intent.chest);
        if(before)return entry.result==null?Reconciliation.PREPARED_NO_EFFECT:refuse(rule,"participants:journal-ahead",Reconciliation.JOURNAL_AHEAD_OF_PARTICIPANTS);
        if(actor.marker.phase!=chest.marker.phase || actor.marker.phase==MarkerPhase.MUTATING)return refuse(rule,"participants:phase",Reconciliation.TORN_PARTICIPANTS);
        if(entry.result==null)return refuse(rule,"participants:no-result",Reconciliation.UNPROVEN);
        if(actor.marker.phase!=MarkerPhase.RESULT)return refuse(rule,"participants:phase-not-result",Reconciliation.UNPROVEN);
        if(!actor.marker.result.equals(entry.result.digest()) || !chest.marker.result.equals(entry.result.digest()))return refuse(rule,"participants:result-marker",Reconciliation.UNPROVEN);
        if(!actor.participant.equals(entry.result.actor) || !chest.participant.equals(entry.result.chest))return refuse(rule,"participants:state",Reconciliation.UNPROVEN);
        return switch(entry.result.live) {case COMPLETE->Reconciliation.SAVED_COMPLETE;case NO_EFFECT->Reconciliation.SAVED_NO_EFFECT;
            case PARTIAL,UNRECEIPTED_EFFECT->refuse(rule,"participants:partial",Reconciliation.PARTIAL_UNRESOLVED);};
    }
    public static byte[] encode(Entry entry) {
        var value=new LinkedHashMap<String,Object>();value.put("schema",entry.intent.pickupPrefix!=null?3L:entry.intent.receiptPrefix==null?1L:2L);value.put("intent",intent(entry.intent));
        if(entry.result!=null)value.put("result",result(entry.result));
        if(entry.verification!=null)value.put("verification",verification(entry.verification));
        byte[] raw=StrictJson.canonical(value).getBytes(StandardCharsets.UTF_8);
        if(raw.length>MAX_RECORD_BYTES)throw new IllegalArgumentException("Deposit record quota");return raw;
    }
    public static Entry decode(byte[] bytes) {
        if(bytes.length>MAX_RECORD_BYTES)throw new IllegalArgumentException("Deposit record quota");
        try {
            var decoder=StandardCharsets.UTF_8.newDecoder().onMalformedInput(java.nio.charset.CodingErrorAction.REPORT).onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT);
            Map<String,Object> row=StrictJson.object(decoder.decode(java.nio.ByteBuffer.wrap(bytes)).toString());
            var fields=new HashSet<>(Set.of("schema","intent"));if(row.containsKey("result"))fields.add("result");if(row.containsKey("verification"))fields.add("verification");keys(row,fields);
            long schema=number(row,"schema");
            if(schema<1 || schema>3 || object(row,"intent").containsKey("receiptPrefix")!=(schema>=2) || object(row,"intent").containsKey("pickupPrefix")!=(schema==3))throw new IllegalArgumentException("Unknown or inconsistent deposit record schema");
            Entry entry=new Entry(intent(object(row,"intent")),row.containsKey("result")?result(object(row,"result")):null,
                    row.containsKey("verification")?verification(object(row,"verification")):null);
            if(!Arrays.equals(encode(entry),bytes))throw new IllegalArgumentException("Noncanonical deposit record");return entry;
        }catch(StrictJson.Invalid|java.nio.charset.CharacterCodingException invalid){throw new IllegalArgumentException("Invalid deposit record",invalid);}
    }
    public static String markerJson(Marker marker) {
        return StrictJson.canonical(Map.of("schema",1L,"effect",marker.effect,"intent",marker.intent,"phase",marker.phase.name(),"result",marker.result));
    }
    public static Marker markerJson(String json) {
        try {
            var row=StrictJson.object(json);keys(row,Set.of("schema","effect","intent","phase","result"));
            if(number(row,"schema")!=1)throw new IllegalArgumentException("Unknown native marker schema");
            Marker marker=new Marker(string(row,"effect"),string(row,"intent"),MarkerPhase.valueOf(string(row,"phase")),string(row,"result"));
            if(!markerJson(marker).equals(json))throw new IllegalArgumentException("Noncanonical native marker");return marker;
        }catch(StrictJson.Invalid invalid){throw new IllegalArgumentException("Invalid native marker",invalid);}
    }
    static Map<String,Object> key(Key key) {return Map.of("world",key.world.toString(),"root",key.root.toString(),"step",key.step.toString(),"attempt",key.attempt.toString(),"generation",key.generation,"ordinal",key.ordinal);}
    static Key key(Map<String,Object> row) {keys(row,Set.of("world","root","step","attempt","generation","ordinal"));return new Key(id(row,"world"),id(row,"root"),id(row,"step"),id(row,"attempt"),number(row,"generation"),integer(row,"ordinal"));}
    static Map<String,Object> participant(Participant p) {return Map.of("kind",p.kind.name(),"dimension",p.dimension,"address",p.address,"incarnation",p.incarnation.toString(),"revision",p.revision,"slots",p.slots.stream().map(s->Map.of("item",s.item,"count",s.count)).toList());}
    static Participant participant(Map<String,Object> row) {
        keys(row,Set.of("kind","dimension","address","incarnation","revision","slots"));Object raw=row.get("slots");
        if(!(raw instanceof List<?> values) || values.size()>27)throw new IllegalArgumentException("Deposit slots");
        var slots=new ArrayList<Slot>();for(Object value:values) {var slot=object(value);keys(slot,Set.of("item","count"));slots.add(new Slot(string(slot,"item"),integer(slot,"count")));}
        return new Participant(Kind.valueOf(string(row,"kind")),string(row,"dimension"),string(row,"address"),id(row,"incarnation"),number(row,"revision"),slots);
    }
    private static Map<String,Object> intent(Intent i) {
        var row=new LinkedHashMap<String,Object>();row.put("key",key(i.key));row.put("principal",i.origin.principal().id().toString());row.put("domain",i.origin.scope().domainId().toString());
        row.put("run",i.run.toString());row.put("operation",i.operation.toString());row.put("actor",participant(i.actor));row.put("chest",participant(i.chest));
        row.put("item",i.item);row.put("actorSlot",i.actorSlot);row.put("chestSlot",i.chestSlot);row.put("capacity",i.capacity);row.put("conditions",conditions(i.conditions));
        if(i.receiptPrefix!=null)row.put("receiptPrefix",i.receiptPrefix.receipts().stream().map(ResourceReceiptPrefixCodec::encode).toList());
        if(i.pickupPrefix!=null)row.put("pickupPrefix",NativeJoinedDeposit.encode(i.pickupPrefix));return row;
    }
    private static Intent intent(Map<String,Object> row) {
        var fields=new HashSet<>(Set.of("key","principal","domain","run","operation","actor","chest","item","actorSlot","chestSlot","capacity","conditions"));
        ResourceReceiptPrefix prefix=null;
        if(row.containsKey("receiptPrefix")) {
            fields.add("receiptPrefix");
            if(!(row.get("receiptPrefix") instanceof List<?> receipts) || receipts.isEmpty() || receipts.size()>63)throw new IllegalArgumentException("Resource prefix quota");
            prefix=new ResourceReceiptPrefix(receipts.stream().map(value->ResourceReceiptPrefixCodec.decode(object(value))).toList());
        }
        NativeJoinedDeposit.Prefix pickup=null;if(row.containsKey("pickupPrefix")){fields.add("pickupPrefix");pickup=NativeJoinedDeposit.decode(object(row,"pickupPrefix"));}
        keys(row,fields);Key key=key(object(row,"key"));
        return new Intent(key,new TrustedContext(new PrincipalRef(id(row,"principal")),new ScopeRef(key.world,id(row,"domain"))),id(row,"run"),id(row,"operation"),
                participant(object(row,"actor")),participant(object(row,"chest")),string(row,"item"),integer(row,"actorSlot"),integer(row,"chestSlot"),integer(row,"capacity"),conditions(object(row,"conditions")),prefix,pickup);
    }
    static Map<String,Object> conditions(Conditions c) {return Map.of("citizen",c.citizen.toString(),"jobRevision",c.jobRevision,"deadline",c.deadlineEpochMillis,"actionDeadline",c.actionDeadlineEpochMillis,"effectsRemaining",c.effectsRemaining,"tick",c.observedTick,
            "maximumReachMilli",c.maximumReachMilli,"observedReachMilli",c.observedReachMilli,"claims",c.claims.stream().map(r->Map.of("id",r.id.toString(),"epoch",r.epoch.toString(),"group",r.group.toString(),"generation",r.generation)).toList(),
            "usage",c.usage.entrySet().stream().collect(java.util.stream.Collectors.toMap(e->e.getKey().name(),Map.Entry::getValue)));}
    static Conditions conditions(Map<String,Object> row) {
        keys(row,Set.of("citizen","jobRevision","deadline","actionDeadline","effectsRemaining","tick","maximumReachMilli","observedReachMilli","claims","usage"));
        if(!(row.get("claims") instanceof List<?> values) || values.size()>4)throw new IllegalArgumentException("Deposit claim bound");
        var claims=new ArrayList<Claim>();for(Object value:values){var claim=object(value);keys(claim,Set.of("id","epoch","group","generation"));claims.add(new Claim(id(claim,"id"),id(claim,"epoch"),id(claim,"group"),number(claim,"generation")));}
        var usage=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);var original=object(row,"usage");for(String kind:original.keySet())usage.put(Budgets.Kind.valueOf(kind),number(original,kind));
        return new Conditions(id(row,"citizen"),number(row,"jobRevision"),number(row,"deadline"),number(row,"actionDeadline"),number(row,"effectsRemaining"),number(row,"tick"),integer(row,"maximumReachMilli"),integer(row,"observedReachMilli"),claims,usage);
    }
    private static Map<String,Object> verification(Verification v) {
        var row=new LinkedHashMap<String,Object>();row.put("outcome",v.outcome.name());row.put("actor",participant(v.actor));row.put("chest",participant(v.chest));
        row.put("actorMarker",markerJson(v.actorMarker));row.put("chestMarker",markerJson(v.chestMarker));row.put("process",v.process.toString());row.put("observedAt",v.observedAt);
        if(v.lineage!=null)row.put("lineage",NativePickup.observation(v.lineage));return row;
    }
    private static Verification verification(Map<String,Object> row) {
        var fields=new HashSet<>(Set.of("outcome","actor","chest","actorMarker","chestMarker","process","observedAt"));
        if(row.containsKey("lineage"))fields.add("lineage");keys(row,fields);
        return new Verification(Reconciliation.valueOf(string(row,"outcome")),participant(object(row,"actor")),participant(object(row,"chest")),
                markerJson(string(row,"actorMarker")),markerJson(string(row,"chestMarker")),id(row,"process"),number(row,"observedAt"),row.containsKey("lineage")?NativePickup.observation(object(row,"lineage")):null);
    }
    private static Map<String,Object> result(Result r) {
        var row=new LinkedHashMap<String,Object>();row.put("intent",r.intent);row.put("live",r.live.name());row.put("actor",participant(r.actor));row.put("chest",participant(r.chest));row.put("failure",r.failure);
        row.put("usage",r.usage.entrySet().stream().collect(java.util.stream.Collectors.toMap(e->e.getKey().name(),Map.Entry::getValue)));if(r.receipt!=null)row.put("receipt",DepositReceiptCodec.encode(r.receipt));return row;
    }
    private static Result result(Map<String,Object> row) {
        var fields=new HashSet<>(Set.of("intent","live","actor","chest","failure","usage"));if(row.containsKey("receipt"))fields.add("receipt");keys(row,fields);
        var usage=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);var values=object(row,"usage");for(String kind:values.keySet())usage.put(Budgets.Kind.valueOf(kind),number(values,kind));
        return new Result(string(row,"intent"),Live.valueOf(string(row,"live")),participant(object(row,"actor")),participant(object(row,"chest")),string(row,"failure"),row.containsKey("receipt")?DepositReceiptCodec.decode(object(row,"receipt")):null,usage);
    }
    static Map<String,Object> object(Object value) {
        if(!(value instanceof Map<?,?> row) || !row.keySet().stream().allMatch(k->k instanceof String))throw new IllegalArgumentException("Deposit object");
        @SuppressWarnings("unchecked")var result=(Map<String,Object>)row;return result;
    }
    static Map<String,Object> object(Map<String,Object> row,String key){return object(row.get(key));}
    static void keys(Map<String,Object> row,Set<String> expected){if(!row.keySet().equals(expected))throw new IllegalArgumentException("Deposit fields");}
    static long number(Map<String,Object> row,String key){if(!(row.get(key) instanceof Long value))throw new IllegalArgumentException("Deposit integer");return value;}
    static int integer(Map<String,Object> row,String key){return Math.toIntExact(number(row,key));}
    static String string(Map<String,Object> row,String key){if(!(row.get(key) instanceof String value))throw new IllegalArgumentException("Deposit string");return value;}
    static UUID id(Map<String,Object> row,String key){return uuid(string(row,key));}
    private static UUID uuid(String value){UUID id=UUID.fromString(value);if(!id.toString().equals(value))throw new IllegalArgumentException("Canonical deposit UUID");return id;}
    static void requireDimension(String dimension) {
        if(dimension==null || dimension.length()>128 || !DIMENSION.matcher(dimension).matches())
            throw new IllegalArgumentException("Dimension");
    }
    static void hash(String value){if(value==null || !SHA256.matcher(value).matches())throw new IllegalArgumentException("Deposit SHA-256");}
    public static String sha(String value){return sha(value.getBytes(StandardCharsets.UTF_8));}
    public static String sha(byte[] bytes){try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));}catch(NoSuchAlgorithmException impossible){throw new IllegalStateException(impossible);}}
}
