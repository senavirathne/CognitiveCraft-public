package dev.aivillages.fabric;

import com.google.gson.Gson;
import java.util.LinkedHashMap;
import java.util.List;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.npc.villager.Villager;

/** Observe actual native navigation on the server without retaining entities or changing control. */
public final class MovementWitness {
    private static final Gson JSON = new Gson();
    private static final boolean ENABLED = java.nio.file.Files.isRegularFile(
            java.nio.file.Path.of(System.getenv("COGNITIVECRAFT_E2E_DIR"), "ek-movement"));

    private static final boolean PROGRESS = java.nio.file.Files.isRegularFile(
            java.nio.file.Path.of(System.getenv("COGNITIVECRAFT_E2E_DIR"), "ek-progress"));

    private MovementWitness() { }

    public static void progress(String event, java.util.Map<String,?> data) {
        if (PROGRESS) System.out.println("EK_PROGRESS " + JSON.toJson(java.util.Map.of(
                "time", System.currentTimeMillis(), "event", event, "data", data)));
    }

    public static void record(Mob mob, String call, boolean accepted) {
        if (!ENABLED || !(mob instanceof Villager actor) || actor.level().isClientSide()) return;
        var nav = actor.getNavigation();
        var path = nav.getPath();
        var row = new LinkedHashMap<String,Object>();
        row.put("time", System.currentTimeMillis());
        row.put("tick", actor.level().getGameTime());
        row.put("actor", actor.getUUID());
        row.put("incarnation", actor.getId());
        row.put("feet", List.of(actor.getX(), actor.getY(), actor.getZ()));
        row.put("call", call);
        row.put("accepted", accepted);
        row.put("controller", GatewayControl.owner(actor));
        row.put("occupied", AiVillages.occupied(actor));
        row.put("done", nav.isDone());
        if (path != null) {
            row.put("path", System.identityHashCode(path));
            var goal = path.getTarget();
            row.put("goal", List.of(goal.getX(),goal.getY(),goal.getZ()));
            row.put("cursor", path.getNextNodeIndex());
        }
        if (!call.equals("tick")) {
            row.put("caller", StackWalker.getInstance().walk(frames -> frames
                    .filter(f -> !f.getClassName().equals(MovementWitness.class.getName()))
                    .filter(f -> !f.getClassName().startsWith("net.minecraft.world.entity.ai.navigation."))
                    .limit(4).map(f -> f.getClassName() + "." + f.getMethodName()).toList()));
        }
        System.out.println("EK_NAV " + JSON.toJson(row));
    }
}
