package dev.aivillages.fabric;

import com.google.gson.JsonParser;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.minecraft.commands.Commands;
import net.minecraft.core.BlockPos;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.ChestBlockEntity;
import net.minecraft.world.level.block.state.BlockState;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

/** Fixture setup only. Ordinary clients exercise the installed release's native adapter. */
public final class J04ClientFixture implements ModInitializer {
    private static final BlockPos UNSUPPORTED = new BlockPos(7, 201, 11);

    @Override public void onInitialize() {
        if (!taggedTestWorld()) return;
        CommandRegistrationCallback.EVENT.register((dispatcher, access, environment) ->
                dispatcher.register(Commands.literal("j04-fixture")
                        .requires(source -> source.getEntity() == null && source.getTextName().equals("Server"))
                        .then(Commands.literal("install-modded-inventory").executes(context -> {
                            var level = context.getSource().getServer().overworld();
                            if (!level.hasChunkAt(UNSUPPORTED) || !level.getBlockState(UNSUPPORTED).is(Blocks.CHEST))
                                return 0;
                            var inventory = new ModdedChest(UNSUPPORTED, level.getBlockState(UNSUPPORTED));
                            level.setBlockEntity(inventory);
                            if (level.getBlockEntity(UNSUPPORTED) != inventory) return 0;
                            System.out.println("J04 protected fixture inventory " + inventory.getClass().getName());
                            return 1;
                        }))));
    }

    private static boolean taggedTestWorld() {
        String directory = System.getenv("COGNITIVECRAFT_E2E_DIR");
        if (directory == null) return false;
        Path marker = Path.of(directory).resolve("j04-fixture.json");
        try {
            if (!Files.isRegularFile(marker) || Files.size(marker) > 512) return false;
            var tag = JsonParser.parseString(Files.readString(marker)).getAsJsonObject();
            return tag.size() == 2 && "J04".equals(tag.get("scope").getAsString())
                    && "storage".equals(tag.get("profile").getAsString());
        } catch (IOException | RuntimeException unavailable) {
            return false;
        }
    }

    static final class ModdedChest extends ChestBlockEntity {
        ModdedChest(BlockPos pos, BlockState state) { super(pos, state); }
    }
}
