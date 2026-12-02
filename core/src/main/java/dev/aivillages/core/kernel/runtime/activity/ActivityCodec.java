package dev.aivillages.core.kernel.runtime.activity;

import dev.aivillages.core.kernel.*;
import dev.aivillages.core.kernel.production.planning.PlanningModel;
import java.util.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static dev.aivillages.core.kernel.runtime.activity.ActivityPayload.*;

/** Strict bounded optional Job-schema-4 payload. Archive rows use the identical representation. */
public final class ActivityCodec {
    private static final int CHUNK=768, MAX_CHUNKS=(4*((EXACT_CHOICE_BYTES+2)/3)+CHUNK-1)/CHUNK;
    private ActivityCodec(){}
    public static Map<String,Object> encode(ActivityPayload p) {
        var row=new LinkedHashMap<String,Object>();row.put("schema",1L);row.put("mode",p.mode().name());row.put("policy",p.policy().name());
        row.put("plannedSteps",(long)p.plannedSteps());if(p.currentStep()!=null)row.put("currentStep",p.currentStep().toString());
        if(p.production()!=null)row.put("production",production(p.production()));
        row.put("blocker",p.blocker().name());row.put("steps",p.steps().stream().map(s->{
            var v=new LinkedHashMap<String,Object>();v.put("id",s.id().toString());v.put("proposal",s.proposal().toString());v.put("token",s.token());
            v.put("bodyDigest",s.bodyDigest());v.put("signature",s.signature());v.put("creditBefore",s.creditBefore());v.put("quantity",s.quantity());
            v.put("artifact",Map.of("name",s.artifact().capability().name(),"version",(long)s.artifact().capability().version(),"sha256",s.artifact().sha256()));
            if(s.choice()!=null) {
                var c=s.choice();
                v.put("choice",c.exactRecipe()?Map.of("deflated",ActivityEncoding.deflate(Base64.getDecoder().decode(c.base64()),EXACT_CHOICE_BYTES),"sha256",c.sha256())
                        :Map.of("base64",c.base64(),"sha256",c.sha256()));
            }
            if(s.integrated()) {
                v.put("invocation",request(s.invocation()));
                v.put("goalCredit",s.goalCredit());
            }
            var q=s.quantities();v.put("quantities",Map.of("demand",q.demand(),"yield",q.yield(),"batches",q.batches(),"produced",q.produced(),"allocation",q.allocation(),"surplus",q.surplus(),"remainders",q.remainders()));
            var maxima=new TreeMap<String,Long>();s.allowance().maxima().forEach((k,n)->maxima.put(k.name(),n));v.put("allowance",Map.of("maxima",maxima,"deadline",s.allowance().deadlineEpochMillis()));
            v.put("preparedRevision",s.preparedRevision());if(s.attempt()!=null)v.put("attempt",s.attempt().toString());
            if(s.assignmentExpiresTick()!=null)v.put("assignmentExpiresTick",s.assignmentExpiresTick());
            if(s.savedPrefixEffects()!=null)v.put("savedPrefixEffects",s.savedPrefixEffects());return v;
        }).toList());
        row.put("checkpoints",p.checkpoints().stream().map(c->Map.of("step",c.step().toString(),"attempt",c.attempt().toString(),"generation",c.generation(),"quantity",c.quantity(),"receipts",c.receipts().stream().map(UUID::toString).toList(),"evidence",c.evidence().name())).toList());
        return row;
    }
    public static ActivityPayload decode(Map<String,Object> row)throws StrictJson.Invalid {
        fields(row,Set.of("schema","mode","policy","plannedSteps","blocker","steps","checkpoints"),Set.of("currentStep","production"));
        if(number(row,"schema","$")!=1)throw new IllegalArgumentException("Activity schema");
        var steps=new ArrayList<Step>();for(Object raw:list(row,"steps",8)) {
            var s=object(raw);fields(s,Set.of("id","proposal","token","bodyDigest","signature","creditBefore","quantity","artifact","quantities","allowance","preparedRevision"),Set.of("choice","attempt","invocation","goalCredit","assignmentExpiresTick","savedPrefixEffects"));
            var a=object(s.get("artifact"));exact(a,"name","version","sha256");var q=object(s.get("quantities"));exact(q,"demand","yield","batches","produced","allocation","surplus","remainders");
            Choice choice=null;
            if(s.containsKey("choice")) {
                var c=object(s.get("choice"));
                if(c.containsKey("deflated")) {
                    exact(c,"deflated","sha256");
                    var bytes=ActivityEncoding.inflate(c.get("deflated"),EXACT_CHOICE_BYTES);
                    choice=new Choice(Base64.getEncoder().encodeToString(bytes),string(c,"sha256","$"),true);
                    choice.recipe();
                } else if(c.containsKey("chunks")) {
                    exact(c,"chunks","sha256");
                    var parts=list(c,"chunks",MAX_CHUNKS);
                    var joined=new StringBuilder();
                    for(var part:parts) {
                        if(!(part instanceof String text) || text.isEmpty() || text.length()>CHUNK)
                            throw new IllegalArgumentException("Invalid exact-choice chunk");
                        joined.append(text);
                    }
                    String base64=joined.toString();
                    if(!chunks(base64).equals(parts))throw new IllegalArgumentException("Noncanonical exact-choice chunks");
                    choice=new Choice(base64,string(c,"sha256","$"),true);
                    choice.recipe();
                } else {
                    exact(c,"base64","sha256");
                    choice=new Choice(string(c,"base64","$"),string(c,"sha256","$"));
                }
            }
            boolean integrated=s.containsKey("invocation");
            if(integrated!=s.containsKey("goalCredit"))throw new IllegalArgumentException("Activity invocation and credit must accompany one another");
            CapabilityRequest invocation=null;
            if(integrated) {
                if(!(RequestCodec.decodeStored(StrictJson.canonical(object(s.get("invocation")))) instanceof RequestCodec.Valid valid))
                    throw new IllegalArgumentException("Invalid persisted activity invocation");
                invocation=valid.request();
            }
            var limits=object(s.get("allowance"));exact(limits,"maxima","deadline");var maxima=new EnumMap<Budgets.Kind,Long>(Budgets.Kind.class);
            for(var e:object(limits.get("maxima")).entrySet())maxima.put(Budgets.Kind.valueOf(e.getKey()),(Long)e.getValue());
            steps.add(new Step(id(s,"id"),id(s,"proposal"),string(s,"token","$"),string(s,"bodyDigest","$"),string(s,"signature","$"),number(s,"creditBefore","$"),number(s,"quantity","$"),
                    new ArtifactRef(new CapabilityId(string(a,"name","$"),Math.toIntExact(number(a,"version","$"))),string(a,"sha256","$")),choice,
                    new Quantities(number(q,"demand","$"),number(q,"yield","$"),number(q,"batches","$"),number(q,"produced","$"),number(q,"allocation","$"),number(q,"surplus","$"),number(q,"remainders","$")),
                    new Budgets.Limits(maxima,number(limits,"deadline","$")),number(s,"preparedRevision","$"),s.containsKey("attempt")?id(s,"attempt"):null,
                    invocation,integrated?number(s,"goalCredit","$"):number(s,"quantity","$"),
                    s.containsKey("assignmentExpiresTick")?number(s,"assignmentExpiresTick","$"):null,
                    s.containsKey("savedPrefixEffects")?Math.toIntExact(number(s,"savedPrefixEffects","$")):null));
        }
        var checkpoints=new ArrayList<Checkpoint>();for(Object raw:list(row,"checkpoints",8)) {
            var c=object(raw);exact(c,"step","attempt","generation","quantity","receipts","evidence");var refs=new ArrayList<UUID>();for(Object id:list(c,"receipts",64))refs.add(UUID.fromString((String)id));
            checkpoints.add(new Checkpoint(id(c,"step"),id(c,"attempt"),number(c,"generation","$"),number(c,"quantity","$"),refs,Evidence.valueOf(string(c,"evidence","$"))));
        }
        return new ActivityPayload(GoalMode.valueOf(string(row,"mode","$")),Policy.valueOf(string(row,"policy","$")),Math.toIntExact(number(row,"plannedSteps","$")),row.containsKey("currentStep")?id(row,"currentStep"):null,steps,checkpoints,Blocker.valueOf(string(row,"blocker","$")),
                row.containsKey("production")?production(object(row.get("production"))):null);
    }
    private static Map<String,Object> production(ProductionControl p) {
        var row=new LinkedHashMap<String,Object>();
        row.put("decisions",p.decisions());row.put("blocker",p.blocker());row.put("checkAt",p.nextCheckMillis());
        if(p.acquisition()!=null) {
            var a=p.acquisition();
            row.put("acquisition",Map.of("dimension",a.dimension(),"minX",a.minX(),"minY",a.minY(),"minZ",a.minZ(),
                    "maxX",a.maxX(),"maxY",a.maxY(),"maxZ",a.maxZ()));
        }
        if(p.additionalSource()!=null) {
            var source=p.additionalSource();
            row.put("additionalSource",Map.of("dimension",source.dimension(),"x",source.x(),"y",source.y(),"z",source.z()));
        }
        if(p.originalStock()!=null)row.put("originalStock",p.originalStock().name());
        if (p.registeredStock() != null) {
            var stock = p.registeredStock();
            var placement = new LinkedHashMap<String,Object>();
            placement.put("version", 1L);
            placement.put("source", registeredStorage(stock.source()));
            placement.put("destination", registeredStorage(stock.destination()));
            if (stock.material() != null) placement.put("material", stock.material());
            row.put("registeredStock", placement);
        }
        if(p.observedDestination())row.put("observedDestination",true);
        if(p.groupedOriginalPlanks())row.put("groupedOriginalPlanks",true);
        if(p.plan()!=null) {
            var covered=new TreeMap<String,List<String>>();
            p.coveredActions().forEach((id,actions)->covered.put(id.toString(),actions));
            row.put("plan",p.plan().encode());
            row.put("covered",covered);
        }
        if(!p.memory().equals(PlanningModel.Memory.empty())) {
            var m=p.memory();var counters=new TreeMap<String,Long>();m.observedUsage().forEach((k,n)->counters.put(k.name(),n));
            var memory=new LinkedHashMap<String,Object>();
            memory.put("world",m.world().toString());memory.put("root",m.root().toString());memory.put("owner",m.owner().toString());
            memory.put("principal",m.context().principal().id().toString());
            memory.put("domain",m.context().scope().domainId().toString());
            memory.put("goal",m.originalGoalDigest());memory.put("signature",m.signature());memory.put("last",m.lastProposalId());
            memory.put("unchanged",m.unchangedChecks());memory.put("checkAt",m.nextCheckMillis());memory.put("budget",m.originalBudgetDigest());
            memory.put("deadline",m.originalDeadlineMillis());memory.put("usage",counters);memory.put("returns",m.returnsUsed());
            row.put("memory",memory);
        }
        return row;
    }
    private static Map<String,Object> registeredStorage(ActivityPayload.RegisteredStorage pin) {
        return Map.of("storage", pin.storage().toString(), "generation", pin.generation(), "topology", pin.topology());
    }
    private static ActivityPayload.RegisteredStorage registeredStorage(Object raw) {
        var row = object(raw);
        exact(row, "storage", "generation", "topology");
        return new ActivityPayload.RegisteredStorage(UUID.fromString(string(row,"storage","$")), number(row,"generation","$"), string(row,"topology","$"));
    }
    private static ProductionControl production(Map<String,Object> row)throws StrictJson.Invalid {
        fields(row,Set.of("decisions","blocker","checkAt"),Set.of("acquisition","memory","plan","covered","additionalSource","originalStock",
                "observedDestination","groupedOriginalPlanks","registeredStock"));
        Cuboid area=null;
        if(row.containsKey("acquisition")) {
            var a=object(row.get("acquisition"));exact(a,"dimension","minX","minY","minZ","maxX","maxY","maxZ");
            area=new Cuboid(string(a,"dimension","$"),integer(a,"minX"),integer(a,"minY"),integer(a,"minZ"),
                    integer(a,"maxX"),integer(a,"maxY"),integer(a,"maxZ"));
        }
        var memory=PlanningModel.Memory.empty();
        if(row.containsKey("memory")) {
            var m=object(row.get("memory"));exact(m,"world","root","owner","principal","domain","goal","signature","last","unchanged","checkAt","budget","deadline","usage","returns");
            var counters=new EnumMap<PlanningModel.Counter,Long>(PlanningModel.Counter.class);
            object(m.get("usage")).forEach((k,n)->counters.put(PlanningModel.Counter.valueOf(k),(Long)n));
            UUID world=id(m,"world");
            memory=new PlanningModel.Memory(world,id(m,"root"),id(m,"owner"),new TrustedContext(new PrincipalRef(id(m,"principal")),new ScopeRef(world,id(m,"domain"))),
                    string(m,"goal","$"),string(m,"signature","$"),string(m,"last","$"),integer(m,"unchanged"),
                    number(m,"checkAt","$"),string(m,"budget","$"),number(m,"deadline","$"),counters,number(m,"returns","$"));
        }
        if(row.containsKey("plan")!=row.containsKey("covered"))throw new IllegalArgumentException("Pinned plan coverage missing");
        ActivityPlan plan=row.containsKey("plan")?ActivityPlan.decode(object(row.get("plan"))):null;
        var covered=new HashMap<UUID,List<String>>();
        if(plan!=null) {
            object(row.get("covered")).forEach((id,value)->{
                if(!(value instanceof List<?> tokens) || tokens.size()>PlanningModel.MAX_ACTIONS)
                    throw new IllegalArgumentException("Pinned action coverage");
                covered.put(UUID.fromString(id),tokens.stream().map(String.class::cast).toList());
            });
        }
        ContainerRef additional=null;
        if(row.containsKey("additionalSource")) {
            var source=object(row.get("additionalSource"));exact(source,"dimension","x","y","z");
            additional=new ContainerRef(string(source,"dimension","$"),integer(source,"x"),integer(source,"y"),integer(source,"z"));
        }
        var originalStock=row.containsKey("originalStock")?OriginalStock.valueOf(string(row,"originalStock","$")):null;
        if(row.containsKey("observedDestination") && !Boolean.TRUE.equals(row.get("observedDestination")))
            throw new IllegalArgumentException("Expected positive original destination observation");
        if(row.containsKey("groupedOriginalPlanks") && !Boolean.TRUE.equals(row.get("groupedOriginalPlanks")))
            throw new IllegalArgumentException("Expected explicit plank grouping");
        return new ProductionControl(area,integer(row,"decisions"),memory,string(row,"blocker","$"),number(row,"checkAt","$"),
                plan,covered,additional,originalStock,row.containsKey("observedDestination"),row.containsKey("groupedOriginalPlanks"),
                registeredStock(row.get("registeredStock")));
    }
    private static ActivityPayload.RegisteredStock registeredStock(Object raw) {
        if (raw == null) return null;
        var row = object(raw);
        fields(row, Set.of("version", "source", "destination"), Set.of("material"));
        if (number(row,"version","$") != 1) throw new IllegalArgumentException("Unknown registered stock version");
        return new ActivityPayload.RegisteredStock(registeredStorage(row.get("source")), registeredStorage(row.get("destination")),
                row.containsKey("material") ? string(row,"material","$") : null);
    }
    private static int integer(Map<String,Object> row,String name){return Math.toIntExact(number(row,name,"$"));}
    private static List<String> chunks(String text) {
        var result=new ArrayList<String>();
        for(int at=0;at<text.length();at+=CHUNK)result.add(text.substring(at,Math.min(text.length(),at+CHUNK)));
        return List.copyOf(result);
    }
    private static Map<String,Object> request(CapabilityRequest request) {
        try{return StrictJson.object(RequestCodec.encode(request));}
        catch(StrictJson.Invalid invalid){throw new IllegalArgumentException("Invalid activity invocation",invalid);}
    }
    private static long number(Map<String,Object> row,String key,String path){if(!(row.get(key) instanceof Long n))throw new IllegalArgumentException("Activity integer");return n;}
    private static String string(Map<String,Object> row,String key,String path){if(!(row.get(key) instanceof String s))throw new IllegalArgumentException("Activity string");return s;}
    private static void exact(Map<String,Object> row,String... names){if(!row.keySet().equals(Set.of(names)))throw new IllegalArgumentException("Activity fields");}
    private static UUID id(Map<String,Object> row,String k)throws StrictJson.Invalid{return UUID.fromString(string(row,k,"$"));}
    private static List<?> list(Map<String,Object> row,String k,int max){if(!(row.get(k) instanceof List<?> v)||v.size()>max)throw new IllegalArgumentException("Activity list bound");return v;}
    @SuppressWarnings("unchecked") private static Map<String,Object> object(Object raw){if(!(raw instanceof Map<?,?> m))throw new IllegalArgumentException("Activity object");return (Map<String,Object>)m;}
    private static void fields(Map<String,Object> row,Set<String> required,Set<String> optional){var allowed=new HashSet<>(required);allowed.addAll(optional);if(!row.keySet().containsAll(required)||!allowed.containsAll(row.keySet()))throw new IllegalArgumentException("Activity fields");}
}
