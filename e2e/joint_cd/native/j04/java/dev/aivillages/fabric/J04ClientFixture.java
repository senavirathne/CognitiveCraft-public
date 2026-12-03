package dev.aivillages.fabric;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.mojang.brigadier.arguments.StringArgumentType;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;
import net.minecraft.commands.Commands;
import net.minecraft.core.BlockPos;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.ChestBlockEntity;
import net.minecraft.world.level.block.state.BlockState;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.UUID;

/** Fixture setup only. Ordinary clients exercise the installed release's native adapter. */
public final class J04ClientFixture implements ModInitializer {
    private static final BlockPos UNSUPPORTED = new BlockPos(7, 201, 11);
    private static final BlockPos PAIR = new BlockPos(5, 201, 35);
    private static final BlockPos HALF = PAIR.east();

    @Override public void onInitialize() {
        String profile = fixtureProfile();
        if (!profile.equals("storage") && !profile.equals("handoff")) return;
        if (profile.equals("storage")) observeChestChunk(Path.of(System.getenv("COGNITIVECRAFT_E2E_DIR")));
        CommandRegistrationCallback.EVENT.register((dispatcher, access, environment) -> {
            var root = Commands.literal("j04-fixture")
                    .requires(source -> source.getEntity() == null && source.getTextName().equals("Server"));
            if (profile.equals("storage")) {
                root.then(Commands.literal("install-modded-inventory").executes(context -> {
                    var level = context.getSource().getServer().overworld();
                    if (!level.hasChunkAt(UNSUPPORTED) || !level.getBlockState(UNSUPPORTED).is(Blocks.CHEST)) return 0;
                    var inventory = new ModdedChest(UNSUPPORTED, level.getBlockState(UNSUPPORTED));
                    level.setBlockEntity(inventory);
                    if (level.getBlockEntity(UNSUPPORTED) != inventory) return 0;
                    System.out.println("J04 protected fixture inventory " + inventory.getClass().getName());
                    return 1;
                }));
            } else {
                root.then(Commands.literal("hold-recipient")
                        .then(Commands.argument("entity", StringArgumentType.word()).executes(context -> {
                            UUID id = UUID.fromString(StringArgumentType.getString(context, "entity"));
                            var level = context.getSource().getServer().overworld();
                            if (!(level.getEntity(id) instanceof Villager recipient) || !recipient.isAlive()) return 0;
                            recipient.removeFreeWill();
                            System.out.println("J04 native stationary recipient " + id);
                            return 1;
                        })));
            }
            dispatcher.register(root);
        });
    }

    private static void observeChestChunk(Path directory) {
        Path armed = directory.resolve("j04-watch-chunk.json");
        Path latest = directory.resolve("j04-chunk-sample.json");
        Path temporary = directory.resolve("j04-chunk-sample.tmp");
        ServerTickEvents.END_SERVER_TICK.register(server -> {
            var level = server.overworld();
            if (level.getGameTime() % 5 != 0 || !Files.isRegularFile(armed)) return;
            var source = level.getChunkSource();
            var chunk = source.getChunkNow(PAIR.getX() >> 4, PAIR.getZ() >> 4);
            var sample = new JsonObject();
            sample.addProperty("gameTick", level.getGameTime());
            sample.addProperty("pid", ProcessHandle.current().pid());
            sample.addProperty("players", server.getPlayerList().getPlayers().size());
            sample.addProperty("forced", source.getForceLoadedChunks().size());
            sample.addProperty("chunkX", PAIR.getX() >> 4);
            sample.addProperty("chunkZ", PAIR.getZ() >> 4);
            sample.addProperty("loaded", chunk != null);
            sample.addProperty("block", chunk == null ? "" : chunk.getBlockState(PAIR).toString());
            sample.addProperty("half", chunk == null ? "" : chunk.getBlockState(HALF).toString());
            try {
                Files.writeString(temporary, sample.toString());
                Files.move(temporary, latest, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (IOException failure) {
                throw new IllegalStateException("Write native chest chunk observation", failure);
            }
        });
    }

    private static String fixtureProfile() {
        String directory = System.getenv("COGNITIVECRAFT_E2E_DIR");
        if (directory == null) return "";
        Path marker = Path.of(directory).resolve("j04-fixture.json");
        try {
            if (!Files.isRegularFile(marker) || Files.size(marker) > 512) return "";
            var tag = JsonParser.parseString(Files.readString(marker)).getAsJsonObject();
            return tag.size() == 2 && "J04".equals(tag.get("scope").getAsString())
                    ? tag.get("profile").getAsString() : "";
        } catch (IOException | RuntimeException unavailable) {
            return "";
        }
    }

    static final class ModdedChest extends ChestBlockEntity {
        ModdedChest(BlockPos pos, BlockState state) { super(pos, state); }
    }
}
