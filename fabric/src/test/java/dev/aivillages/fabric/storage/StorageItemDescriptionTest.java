package dev.aivillages.fabric.storage;

import dev.aivillages.core.kernel.storage.StorageCapabilities.Item;
import net.minecraft.SharedConstants;
import net.minecraft.core.Holder;
import net.minecraft.core.component.DataComponentMap;
import net.minecraft.core.component.DataComponents;
import net.minecraft.network.chat.Component;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

final class StorageItemDescriptionTest {
    @BeforeAll static void bootstrap() {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
    }

    private static ItemStack stack(net.minecraft.world.item.Item type, int limit) {
        var components = DataComponentMap.builder().set(DataComponents.MAX_STACK_SIZE, limit).build();
        return new ItemStack(Holder.direct(type, components), 1);
    }

    private int encodes;

    private Item encode(ItemStack stack) {
        encodes++;
        return new Item("test:probe", "%064x".formatted(encodes), stack.getMaxStackSize(),
                stack.getComponentsPatch().isEmpty(), false);
    }

    @Test void reuseOnlyTheCountIndependentDescriptionInOneTick() {
        var descriptor = new MinecraftStorageAdapter.ItemDescription(this::encode);
        var probe = stack(Items.STICK, 64);
        var initial = descriptor.describe(probe, 16);
        for (int count : new int[]{10, 1, 2, 1, 10, 1, 2, 1})
            assertSame(initial, descriptor.describe(probe.copyWithCount(count), 16));
        assertEquals(1, encodes);
        assertNotSame(initial, descriptor.describe(probe, 17));
        assertNotSame(initial, descriptor.describe(probe, 16));
        assertEquals(3, encodes);
        assertThrows(IllegalArgumentException.class, () -> descriptor.describe(ItemStack.EMPTY, 16));
    }

    @Test void replacementAndPatchedStacksAlwaysSeeTheirOwnComponents() {
        var descriptor = new MinecraftStorageAdapter.ItemDescription(this::encode);
        var nativeStack = stack(Items.STICK, 64);
        var initial = descriptor.describe(nativeStack, 42);
        nativeStack.set(DataComponents.CUSTOM_NAME, Component.literal("changed"));
        assertFalse(descriptor.describe(nativeStack, 42).defaultComponents());
        nativeStack.set(DataComponents.CUSTOM_NAME, Component.literal("other"));
        assertFalse(descriptor.describe(nativeStack, 42).defaultComponents());
        assertEquals(3, encodes);
        var replacement = stack(Items.STICK, 16);
        assertEquals(16, descriptor.describe(replacement, 42).maxStack());
        assertNotSame(initial, descriptor.describe(stack(Items.STRING, 16), 42));
        assertEquals(5, encodes);
    }
}
