package dev.aivillages.fabric.logistics;

import java.util.ArrayList;
import net.minecraft.SharedConstants;
import net.minecraft.core.component.DataComponents;
import net.minecraft.network.chat.Component;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.SimpleContainer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import static dev.aivillages.fabric.logistics.MinecraftTransferAdapter.*;
import static org.junit.jupiter.api.Assertions.*;

final class MinecraftTransferAdapterTest {
    @BeforeAll static void startRegistry() {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
    }

    @Test void snapshotsDetectChangesOutsideTheRequestedStackAndAcrossBothHalves() {
        var left = new SimpleContainer(27);
        var right = new SimpleContainer(27);
        left.setItem(0, new ItemStack(Items.STICK, 4));
        right.setItem(26, new ItemStack(Items.STONE, 2));
        var slots = new ArrayList<NativeSlot>();
        appendSlots(slots, left);
        appendSlots(slots, right);
        var revision = new Revision(slots);
        assertTrue(revision.unchanged());
        right.getItem(26).shrink(1);
        assertFalse(revision.unchanged());
        right.getItem(26).grow(1);
        assertTrue(revision.unchanged());
        right.getItem(26).set(DataComponents.CUSTOM_NAME, Component.literal("changed"));
        assertFalse(revision.unchanged());
        right.setItem(26, new ItemStack(Items.STONE, 2));
        assertTrue(revision.unchanged());
        left.setItem(0, new ItemStack(Items.STONE, 4));
        assertFalse(revision.unchanged());
    }

    @Test void carrierRevisionCoversEmptySlotsAndMovesWithTheSameTotalCount() {
        var carrier = new SimpleContainer(8);
        carrier.setItem(0, new ItemStack(Items.STICK, 4));
        var slots = new ArrayList<NativeSlot>();
        appendSlots(slots, carrier);
        var revision = new Revision(slots);
        carrier.setItem(7, carrier.removeItem(0, 2));
        assertFalse(revision.unchanged());
        carrier.getItem(0).grow(2);
        assertFalse(revision.unchanged());
    }

    @Test void notifyBothParticipantsOnceAtTheEndOfTheWrite() {
        var left = new CountingContainer();
        var right = new CountingContainer();
        var slots = new ArrayList<NativeSlot>();
        appendSlots(slots, left);
        appendSlots(slots, right);
        notifyParticipants(slots);
        assertEquals(1, left.notifications);
        assertEquals(1, right.notifications);
    }

    private static final class CountingContainer extends SimpleContainer {
        int notifications;
        CountingContainer() { super(27); }
        @Override public void setChanged() { notifications++; }
    }
}
