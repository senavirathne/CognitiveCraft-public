package dev.aivillages.fabric;

import java.util.Arrays;
import dev.aivillages.core.kernel.RecipeProduction;
import dev.aivillages.core.kernel.ResourceDelivery;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Block;
import net.minecraft.tags.BlockTags;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.level.block.RotatedPillarBlock;
import dev.aivillages.core.kernel.LogAcquisition;

/** Exact registered identities. A category alone never proves a safe break or matching loot. */
final class FabricResourceItems {
    private FabricResourceItems() { }
    static Item item(ResourceDelivery.ItemIdentity identity) {
        return switch (identity.id()) {
            case "minecraft:oak_log" -> Items.OAK_LOG;
            case "minecraft:birch_log" -> Items.BIRCH_LOG;
            case "minecraft:oak_planks" -> Items.OAK_PLANKS;
            case "minecraft:birch_planks" -> Items.BIRCH_PLANKS;
            case "minecraft:stick" -> Items.STICK;
            case "minecraft:wooden_axe" -> Items.WOODEN_AXE;
            case "minecraft:crafting_table" -> Items.CRAFTING_TABLE;
            default -> isLog(identity) ? log(identity).asItem() : additionalPlankItem(identity);
        };
    }
    private static Item additionalPlankItem(ResourceDelivery.ItemIdentity identity) {
        // This lookup is restricted to exact input/output identities of the finite recipe catalogue.
        if (Arrays.stream(RecipeProduction.PlankMaterial.values())
                .noneMatch(material -> material.inputs().contains(identity.id()) || material.output().equals(identity.id())))
            throw new IllegalArgumentException("Unregistered resource item");
        var item = BuiltInRegistries.ITEM.getValue(Identifier.parse(identity.id()));
        if (item == Items.AIR) throw new IllegalArgumentException("Missing installed resource item");
        return item;
    }
    static boolean isLog(ResourceDelivery.ItemIdentity identity) {
        return naturalLog(identity) != null;
    }
    static Block log(ResourceDelivery.ItemIdentity identity) {
        var block = naturalLog(identity);
        if (block == null) throw new IllegalArgumentException("Unsupported log block");
        return block;
    }
    private static Block naturalLog(ResourceDelivery.ItemIdentity identity) {
        if (!identity.components().equals("default") || !LogAcquisition.itemKey(identity.id())) return null;
        var key = Identifier.parse(identity.id());
        if (!(BuiltInRegistries.ITEM.getValue(key) instanceof BlockItem item)) return null;
        var block = item.getBlock();
        if (block.getClass() != RotatedPillarBlock.class || block.asItem() != item
                || !key.equals(BuiltInRegistries.BLOCK.getKey(block)) || !key.equals(BuiltInRegistries.ITEM.getKey(item)))
            return null;
        var state = block.defaultBlockState();
        return state.is(BlockTags.OVERWORLD_NATURAL_LOGS) && !state.requiresCorrectToolForDrops()
                && !state.hasBlockEntity() ? block : null;
    }
}
