package dev.aivillages.fabric;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import dev.aivillages.fabric.storage.StorageMarkerAccess;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.tags.TagKey;
import net.minecraft.resources.Identifier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.entity.EntityPersistentStorage;
import net.minecraft.world.level.entity.PersistentEntitySectionManager;

import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import java.util.function.Predicate;

/**
 * J05 test-only witness for the frozen save-cut matrix.
 *
 * <p>It never performs an effect, grant or settlement. When armed by the harness it observes the release's
 * native cut points, saves only the participants the frozen cut names, writes a durable witness, and holds the
 * server thread so the harness can SIGKILL the process at exactly that boundary.
 */
public final class IntegratedCrashBoundaryFixture implements ModInitializer {
    private static final long HOLD_SECONDS = 150;
    private final Gson json = new Gson();
    private final UUID process = UUID.randomUUID();
    private final List<Map<String, Object>> sequence = new ArrayList<>();
    private MinecraftServer server;
    private boolean prepared;
    private boolean fired;

    @Override public void onInitialize() {
        String directory = System.getenv("COGNITIVECRAFT_E2E_DIR");
        if (directory == null) return;
        Path root = Path.of(directory);
        JsonObject request = request(root.resolve("j05-cut.json"));
        if (request == null) return;
        ServerLifecycleEvents.SERVER_STARTED.register(started -> server = started);
        NativeCutPoints.observe(cut -> observe(root, request, cut));
        System.out.println("J05 cut armed " + request.get("case").getAsString() + " process=" + process);
    }

    private void observe(Path root, JsonObject request, NativeCutPoints.Cut cut) {
        if (fired || server == null || !server.isSameThread()) return;
        var level = server.overworld();
        var reached = new LinkedHashMap<String, Object>();
        reached.put("point", cut.point().wire());
        reached.put("subject", cut.subject().toString());
        reached.put("attempt", cut.attempt() == null ? null : cut.attempt().toString());
        reached.put("generation", cut.generation());
        reached.put("gameTick", level.getGameTime());
        sequence.add(reached);
        append(root.resolve("j05-reached.jsonl"), reached);
        String point = cut.point().wire();
        if (!prepared && request.has("prepare_save") && !request.get("prepare_save").isJsonNull()
                && point.equals(request.get("prepare_save").getAsString())) {
            prepared = true;
            server.saveEverything(true, true, true);
            write(root.resolve("j05-prepared.json"), Map.of("process", process, "pid", ProcessHandle.current().pid(),
                    "point", point, "gameTick", level.getGameTime(), "vector", vector(level, request)));
            return;
        }
        if (!point.equals(request.get("point").getAsString())) return;
        fired = true;
        var saved = new ArrayList<Map<String, Object>>();
        boolean blocks = false;
        for (var element : request.getAsJsonArray("save")) {
            String name = element.getAsString();
            var participant = request.getAsJsonObject("participants").getAsJsonObject(name);
            if (participant.has("container")) {
                if (!blocks) level.getChunkSource().save(true);
                blocks = true;
                saved.add(Map.of("participant", name, "method", "ServerChunkCache.save(true)"));
            } else {
                var id = UUID.fromString(participant.get("entity").getAsString());
                var entity = level.getEntity(id);
                if (entity == null) throw new IllegalStateException("J05 save participant unavailable " + name);
                var chunk = entity.chunkPosition();
                saveEntityChunk(level, chunk.pack());
                saved.add(Map.of("participant", name, "method", "PersistentEntitySectionManager.storeChunkSections",
                        "chunk", List.of(chunk.x(), chunk.z())));
            }
        }
        var witness = new LinkedHashMap<String, Object>();
        witness.put("scope", "J05");
        witness.put("case", request.get("case").getAsString());
        witness.put("nonce", request.get("nonce").getAsString());
        witness.put("process", process);
        witness.put("pid", ProcessHandle.current().pid());
        witness.put("thread", Thread.currentThread().getName());
        witness.put("point", point);
        witness.put("cut", reached);
        witness.put("sequence", List.copyOf(sequence));
        witness.put("saved", saved);
        witness.put("live", vector(level, request));
        witness.put("chunks", chunks(level, request));
        witness.put("marker", marker(level, request));
        witness.put("time", System.currentTimeMillis());
        write(root.resolve("j05-witness.json"), witness);
        long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(HOLD_SECONDS);
        while (System.nanoTime() < until) {
            try { Thread.sleep(10); }
            catch (InterruptedException stopped) { Thread.currentThread().interrupt(); break; }
        }
        // Never let an unwitnessed process continue past the frozen boundary.
        write(root.resolve("j05-expired.json"), Map.of("process", process, "pid", ProcessHandle.current().pid()));
        Runtime.getRuntime().halt(86);
    }

    private static void saveEntityChunk(ServerLevel level, long chunk) {
        try {
            var managerField = ServerLevel.class.getDeclaredField("entityManager");
            managerField.setAccessible(true);
            var manager = (PersistentEntitySectionManager<?>) managerField.get(level);
            var store = PersistentEntitySectionManager.class.getDeclaredMethod("storeChunkSections", long.class, Consumer.class);
            store.setAccessible(true);
            Consumer<Object> unchanged = entity -> { };
            if (!(boolean) store.invoke(manager, chunk, unchanged))
                throw new IllegalStateException("J05 entity chunk was not ready to save");
            var storageField = PersistentEntitySectionManager.class.getDeclaredField("permanentStorage");
            storageField.setAccessible(true);
            ((EntityPersistentStorage<?>) storageField.get(manager)).flush(true);
        } catch (ReflectiveOperationException unknown) {
            throw new IllegalStateException("Unknown native entity save hook", unknown);
        }
    }

    private static List<Integer> vector(ServerLevel level, JsonObject request) {
        var counts = new ArrayList<Integer>();
        for (var name : request.getAsJsonArray("order")) {
            var participant = request.getAsJsonObject("participants").getAsJsonObject(name.getAsString());
            Predicate<ItemStack> item = matcher((participant.has("item") ? participant : request).get("item").getAsString());
            Container container = null;
            if (participant.has("container")) {
                if (level.getBlockEntity(pos(participant)) instanceof Container block) container = block;
            } else if (level.getEntity(UUID.fromString(participant.get("entity").getAsString())) instanceof Villager villager) {
                container = villager.getInventory();
            }
            int count = -1;
            if (container != null) {
                count = 0;
                for (int slot = 0; slot < container.getContainerSize(); slot++) {
                    var stack = container.getItem(slot);
                    if (item.test(stack)) count += stack.getCount();
                }
            }
            counts.add(count);
        }
        return counts;
    }

    /** A registry id, or "#namespace:tag" for every item of an item tag. */
    private static Predicate<ItemStack> matcher(String id) {
        if (id.startsWith("#")) {
            var tag = TagKey.create(Registries.ITEM, Identifier.parse(id.substring(1)));
            return stack -> stack.is(tag);
        }
        Item item = BuiltInRegistries.ITEM.getValue(Identifier.parse(id));
        return stack -> stack.is(item);
    }

    private static Map<String, List<Integer>> chunks(ServerLevel level, JsonObject request) {
        var result = new LinkedHashMap<String, List<Integer>>();
        for (var entry : request.getAsJsonObject("participants").entrySet()) {
            var participant = entry.getValue().getAsJsonObject();
            if (participant.has("container")) {
                var p = pos(participant);
                result.put(entry.getKey(), List.of(p.getX() >> 4, p.getZ() >> 4));
            } else {
                var entity = level.getEntity(UUID.fromString(participant.get("entity").getAsString()));
                if (entity != null) result.put(entry.getKey(), List.of(entity.chunkPosition().x(), entity.chunkPosition().z()));
            }
        }
        return result;
    }

    private static Map<String, Object> marker(ServerLevel level, JsonObject request) {
        var result = new LinkedHashMap<String, Object>();
        for (var entry : request.getAsJsonObject("participants").entrySet()) {
            var participant = entry.getValue().getAsJsonObject();
            if (!participant.has("container")) continue;
            if (level.getBlockEntity(pos(participant)) instanceof StorageMarkerAccess access) {
                var marker = access.cognitivecraft$marker();
                result.put(entry.getKey(), marker == null ? null
                        : Map.of("incarnation", marker.incarnation().toString(), "generation", marker.generation()));
            }
        }
        return result;
    }

    private static BlockPos pos(JsonObject participant) {
        var p = participant.getAsJsonArray("container");
        return new BlockPos(p.get(0).getAsInt(), p.get(1).getAsInt(), p.get(2).getAsInt());
    }

    private static JsonObject request(Path path) {
        try {
            if (!Files.isRegularFile(path) || Files.size(path) > 8192) return null;
            var request = JsonParser.parseString(Files.readString(path)).getAsJsonObject();
            return "J05".equals(request.get("scope").getAsString()) ? request : null;
        } catch (IOException | RuntimeException unavailable) {
            return null;
        }
    }

    private void append(Path path, Object value) {
        try (var channel = FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.WRITE, StandardOpenOption.APPEND)) {
            channel.write(StandardCharsets.UTF_8.encode(json.toJson(value) + "\n"));
            channel.force(true);
        } catch (IOException failure) {
            throw new IllegalStateException("J05 reached-point log", failure);
        }
    }

    private void write(Path target, Object value) {
        try {
            Path staged = target.resolveSibling(target.getFileName() + ".next");
            try (var channel = FileChannel.open(staged, StandardOpenOption.CREATE, StandardOpenOption.WRITE,
                    StandardOpenOption.TRUNCATE_EXISTING)) {
                channel.write(StandardCharsets.UTF_8.encode(json.toJson(value)));
                channel.force(true);
            }
            Files.move(staged, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } catch (IOException failure) {
            throw new IllegalStateException("J05 witness write", failure);
        }
    }
}
