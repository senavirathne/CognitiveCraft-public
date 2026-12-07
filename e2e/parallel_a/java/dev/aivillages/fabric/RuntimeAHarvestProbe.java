package dev.aivillages.fabric;

import com.google.gson.*;
import dev.aivillages.fabric.runtime.evidence.FabricHarvestProtocol;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicReference;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.*;
import net.minecraft.server.MinecraftServer;

/** Test-only observation and actual vanilla save/cut control. It cannot mint receipts or execute harvest. */
public final class RuntimeAHarvestProbe implements ModInitializer {
    private final Path root=Path.of(System.getenv("COGNITIVECRAFT_E2E_DIR"));
    private final Gson json=new Gson();private final UUID process=UUID.randomUUID();
    private final ScheduledExecutorService writer=Executors.newSingleThreadScheduledExecutor(r->new Thread(r,"runtime-a-a06"));
    private final AtomicReference<JsonObject> request=new AtomicReference<>();
    private final AtomicReference<Object> pending=new AtomicReference<>();
    private String seen="";private boolean ready,adoptionHeld;
    private JsonObject adoptionClock;
    private Long savedPickupBootTick;
    @Override public void onInitialize() {
        if(!"true".equalsIgnoreCase(System.getenv("COGNITIVECRAFT_A06_HARVEST_PROBE"))){writer.shutdown();return;}
        var clockFile=root.resolve("server/adoption-cohort-clock.json");
        if(Files.isRegularFile(clockFile))try {
            if(Files.size(clockFile)>4096)throw new IllegalArgumentException("Bounded adoption clock request");
            adoptionClock=JsonParser.parseString(Files.readString(clockFile)).getAsJsonObject();
            String caseId=adoptionClock.get("case").getAsString();
            if(adoptionClock.get("schema").getAsInt()!=1 || !Set.of("W6-003","heldout-W6-003").contains(caseId)
                    || adoptionClock.getAsJsonObject("key").get("ordinal").getAsInt()!=2
                    || !adoptionClock.getAsJsonObject("expected").get("phase").getAsString().equals("RESULT"))
                throw new IllegalArgumentException("An original saved P clock is required");
            UUID.fromString(adoptionClock.get("id").getAsString());
            if(caseId.equals("heldout-W6-003"))ServerLifecycleEvents.SERVER_STARTED.register(this::holdFirstSavedPickup);
        }catch(Exception invalid){throw new IllegalStateException("Invalid read-only adoption clock",invalid);}
        writer.scheduleWithFixedDelay(this::poll,0,100,TimeUnit.MILLISECONDS);
        ServerTickEvents.END_SERVER_TICK.register(server->{
            JsonObject active=null;
            try {
                var kernel=AiVillages.kernel();if(kernel==null)return;var protocol=kernel.harvestEvidenceOwner();if(protocol==null)return;
                var evidence=protocol.evidence();
                if(!ready){
                    ready=true;
                    var body=Map.of("process",process,"pid",ProcessHandle.current().pid(),"world",evidence.snapshot().world(),
                            "availableProcessors",Runtime.getRuntime().availableProcessors(),
                            "inputArguments",java.lang.management.ManagementFactory.getRuntimeMXBean().getInputArguments());
                    writer.execute(()->write("harvest-ready.json",body));
                }
                var stageViews=stages(kernel);
                holdAdoption(server,kernel,stageViews);
                pending.set(Map.ofEntries(Map.entry("process",process),Map.entry("runtime",kernel.runtimeStorageView()),Map.entry("time",System.currentTimeMillis()),Map.entry("gameTick",server.overworld().getGameTime()),
                        Map.entry("journal",evidence.snapshot()),Map.entry("pending",evidence.pending()),Map.entry("fenced",evidence.fenced()),Map.entry("reconciliation",stageViews.get("HARVEST").get("reconciliation")),Map.entry("protectedJobs",evidence.protectedJobs()),Map.entry("metrics",stageViews.get("HARVEST").get("metrics")),Map.entry("membershipBirths",protocol.membershipBirths()),Map.entry("stages",stageViews)));
                var command=request.getAndSet(null);if(command==null)return;active=command;
                String id=command.get("id").getAsString(),op=command.get("op").getAsString();
                if(op.equals("storage-contracts")){reply(id,RuntimeAEntityStorageChecks.run(server,root),null);return;}
                if(op.equals("arm")) {
                    String point=command.get("point").getAsString(),stage=command.has("stage")?command.get("stage").getAsString():"HARVEST";
                    String token=UUID.fromString(command.get("token").getAsString()).toString();boolean save=command.get("save").getAsBoolean();
                    switch(stage) {
                        case "HARVEST"->{FabricHarvestProtocol.Point.valueOf(point);protocol.observe(actual->{if(actual.name().equals(point))barrier(server,protocol,stage,point,token,save);});}
                        case "PICKUP"->{var pickup=Objects.requireNonNull(kernel.pickupEvidenceOwner());dev.aivillages.fabric.runtime.evidence.FabricPickupProtocol.Point.valueOf(point);pickup.observe(actual->{if(actual.name().equals(point))barrier(server,protocol,stage,point,token,save);});}
                        case "DEPOSIT"->{var deposit=Objects.requireNonNull(kernel.depositEvidenceOwner());dev.aivillages.fabric.runtime.evidence.FabricDepositProtocol.Point.valueOf(point);deposit.observe(actual->{if(actual.name().equals(point))barrier(server,protocol,stage,point,token,save);});}
                        default->throw new IllegalArgumentException("Unsupported original stage");
                    }
                    reply(id,Map.of("status","PASS","stage",stage,"point",point,"token",token),null);return;
                }
                throw new IllegalArgumentException("Unknown A06 harvest observation operation");
            }catch(IllegalStateException starting){if(active!=null)reply(active.get("id").getAsString(),null,starting);}
            catch(Throwable error){if(active!=null)reply(active.get("id").getAsString(),null,error);else System.err.println("A06 harvest observer: "+error);}
        });
        ServerLifecycleEvents.SERVER_STOPPED.register(server->{writer.shutdown();flush();});
    }
    private void holdFirstSavedPickup(MinecraftServer server) {
        try {
            int frozen=server.getCommands().getDispatcher().execute("tick freeze",server.createCommandSourceStack());
            if(frozen!=1)throw new IllegalStateException("Saved pickup startup clock did not freeze");
            savedPickupBootTick=server.overworld().getGameTime();
        }catch(com.mojang.brigadier.exceptions.CommandSyntaxException failure){
            throw new IllegalStateException("Native saved pickup startup clock refused",failure);
        }
    }
    /** Preserve an already proved saved cohort during its additional adoption-only re-kill. */
    private void holdAdoption(MinecraftServer server,KernelSession kernel,Map<String,Map<String,Object>> views)throws Exception {
        if(adoptionClock==null || adoptionHeld)return;
        var pickup=kernel.pickupEvidenceOwner();if(pickup==null)return;
        var expected=adoptionClock.getAsJsonObject("expected");String token=expected.get("effect").getAsString();
        var entry=pickup.evidence().snapshot().entries().stream().filter(e->e.token().equals(token)).findFirst().orElse(null);
        if(entry==null || entry.result()==null || !entry.result().live().name().equals("COMPLETE"))return;
        if(!json.toJsonTree(entry.intent().key()).equals(adoptionClock.get("key"))
                || !entry.intent().digest().equals(expected.get("intent").getAsString())
                || !entry.result().digest().equals(expected.get("result").getAsString()))
            throw new IllegalStateException("Adoption clock original key/result differs");
        var proof=pickup.evidence().reconcile(entry.intent().key());
        if(proof==null || !proof.result().name().equals("SAVED_COMPLETE"))return;
        var job=kernel.jobLifecycleOwner().snapshot().jobs().stream().filter(j->j.id().equals(entry.intent().key().step())).findFirst().orElse(null);
        if(job==null || !job.state().name().equals("INTERRUPTED") || job.current()==null || !job.current().uncertain()
                || job.generation()!=entry.intent().key().generation() || !job.current().id().equals(entry.intent().key().attempt()))return;
        boolean firstSaved=adoptionClock.get("case").getAsString().equals("heldout-W6-003");
        if(firstSaved && (savedPickupBootTick==null || savedPickupBootTick!=server.overworld().getGameTime()
                || !server.tickRateManager().isFrozen()))throw new IllegalStateException("Saved pickup advanced before native inspection");
        int frozen=firstSaved?1:server.getCommands().getDispatcher().execute("tick freeze",server.createCommandSourceStack());
        if(frozen!=1)throw new IllegalStateException("Read-only adoption clock did not freeze");
        var receipt=new LinkedHashMap<>(Map.ofEntries(Map.entry("schema",1),Map.entry("request",adoptionClock),
                Map.entry("process",process),Map.entry("pid",ProcessHandle.current().pid()),Map.entry("time",System.currentTimeMillis()),
                Map.entry("gameTick",server.overworld().getGameTime()),Map.entry("key",entry.intent().key()),
                Map.entry("marker",Map.of("schema",1,"effect",entry.token(),"intent",entry.intent().digest(),"phase","RESULT","result",entry.result().digest())),
                Map.entry("classification",proof.result().name()),Map.entry("originalJob",job),
                Map.entry("commands",List.of(Map.of("command","tick freeze","result",frozen)))));
        if(firstSaved)receipt.put("bootGameTick",savedPickupBootTick);
        write("adoption-cohort-clock-reached.json",receipt);
        adoptionHeld=true;
    }
    private void barrier(MinecraftServer server,FabricHarvestProtocol protocol,String stage,String point,String token,boolean save) {
        var commands=new ArrayList<Map<String,Object>>();
        try {
            int freeze=server.getCommands().getDispatcher().execute("tick freeze",server.createCommandSourceStack());
            commands.add(Map.of("command","tick freeze","result",freeze));
            if(save) {
                int saved=server.getCommands().getDispatcher().execute("save-all flush",server.createCommandSourceStack());
                if(saved!=1)throw new IllegalStateException("Native save-all flush did not acknowledge");commands.add(Map.of("command","save-all flush","result",saved));
            }
        }catch(com.mojang.brigadier.exceptions.CommandSyntaxException failure){throw new IllegalStateException("Native harvest cut command refused",failure);}
        // Save completion and the exact original Job state are recorded before the driver kills this JVM.
        var body=new LinkedHashMap<String,Object>();body.put("process",process);body.put("pid",ProcessHandle.current().pid());body.put("point",point);body.put("stage",stage);body.put("token",token);body.put("time",System.currentTimeMillis());
        body.put("commands",commands);body.put("journal",protocol.evidence().snapshot());body.put("runtime",AiVillages.kernel().runtimeStorageView());body.put("metrics",protocol.metrics());body.put("membershipBirths",protocol.membershipBirths());body.put("stages",stages(AiVillages.kernel()));
        write("harvest-cut-reached.json",body);
        long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(60);
        while(System.nanoTime()<until)try{Thread.sleep(10);}catch(InterruptedException stopped){Thread.currentThread().interrupt();throw new IllegalStateException(stopped);}
        throw new IllegalStateException("Intended harvest process kill was not witnessed");
    }
    private Map<String,Map<String,Object>> stages(KernelSession kernel) {
        var result=new LinkedHashMap<String,Map<String,Object>>();var h=kernel.harvestEvidenceOwner();var hc=new LinkedHashMap<String,String>();
        var hr=new LinkedHashMap<String,String>();
        for(var e:h.evidence().snapshot().entries()){var r=h.reconcile(e.intent().key());hc.put(e.token(),r.result().name());if(r.rule()!=null)hr.put(e.token(),r.rule());}
        result.put("HARVEST",Map.of("journal",h.evidence().snapshot(),"pending",h.evidence().pending(),"fenced",h.evidence().fenced(),"reconciliation",hc,"reconciliationRules",hr,"metrics",h.metrics()));
        var p=kernel.pickupEvidenceOwner();if(p!=null) {
            var pc=new LinkedHashMap<String,String>();var pr=new LinkedHashMap<String,String>();
            for(var e:p.evidence().snapshot().entries()){var r=p.evidence().reconcile(e.intent().key());pc.put(e.token(),r.result().name());if(r.rule()!=null)pr.put(e.token(),r.rule());}
            result.put("PICKUP",Map.of("journal",p.evidence().snapshot(),"pending",p.evidence().pending(),"fenced",p.evidence().fenced(),"reconciliation",pc,"reconciliationRules",pr,
                    "metrics",Map.of("captureNanos",p.captureNanos(),"captureCpuNanos",p.captureCpuNanos(),"capturePhaseNames",p.capturePhaseNames(),
                            "capturePhaseNanos",p.capturePhaseNanos(),"acknowledgementNanos",p.evidence().acknowledgementNanos())));
        }
        var d=kernel.depositEvidenceOwner();if(d!=null) {
            var dc=new LinkedHashMap<String,String>();var decidingRules=new LinkedHashMap<String,String>();
            for(var e:d.evidence().snapshot().entries()){var r=d.reconcile(e.intent().key());dc.put(e.token(),r.result().name());if(r.rule()!=null)decidingRules.put(e.token(),r.rule());}
            result.put("DEPOSIT",Map.of("journal",d.evidence().snapshot(),"pending",d.evidence().pending(),"fenced",d.evidence().fenced(),"reconciliation",dc,"reconciliationRules",decidingRules,"metrics",d.metrics()));
        }
        return result;
    }
    private void poll() {
        flush();try {
            Path path=root.resolve("server/harvest-request.json");if(!Files.isRegularFile(path) || Files.size(path)>4096)return;
            var command=JsonParser.parseString(Files.readString(path)).getAsJsonObject();String id=command.get("id").getAsString();
            if(id.equals(seen) || !process.toString().equals(command.get("process").getAsString()))return;
            seen=id;request.compareAndSet(null,command);
        }catch(Exception error){System.err.println("A06 harvest request read: "+error);}
    }
    private void flush(){Object value=pending.getAndSet(null);if(value!=null)write("harvest-snapshot.json",value);}
    private void reply(String id,Object result,Throwable error){writer.execute(()->write("harvest-response.json",Map.of("process",process,"id",id,"status",error==null?"PASS":"FAIL","value",error==null?result:Map.of("failure",error.toString()))));}
    private void write(String name,Object value) {
        try {
            Path target=root.resolve("server/"+name),staged=target.resolveSibling(name+".next");Files.createDirectories(target.getParent());
            Files.writeString(staged,json.toJson(value),StandardCharsets.UTF_8);Files.move(staged,target,StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
        }catch(Exception error){throw new IllegalStateException("A06 harvest evidence write",error);}
    }
}
