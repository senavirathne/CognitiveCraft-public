package dev.aivillages.fabric.joint;

import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.interaction.contract.InteractionCodec;
import dev.aivillages.core.kernel.interaction.contract.InteractionWire;
import dev.aivillages.core.kernel.runtime.activity.ActivityRuntime;
import dev.aivillages.core.kernel.runtime.activity.ProductionActivityPlanner;
import dev.aivillages.core.kernel.storage.contract.StorageCodec;
import dev.aivillages.core.kernel.storage.contract.StorageWire;
import dev.aivillages.providers.interaction.ConversationProvider;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class CombinedCompilationTest {
    @Test
    void coexistingCodecsRetainTheFrozenVersionAndRefuseUnknownVersions() {
        assertEquals("cc.cd/1.0.0", InteractionWire.VERSION);
        assertEquals(InteractionWire.VERSION, StorageWire.VERSION);
        String unknownVersion = "{\"body\":{},\"kind\":\"StorageSelector\",\"schema\":\"cc.cd/9.0.0\"}\n";
        assertThrows(IllegalArgumentException.class, () -> new InteractionCodec().decode(unknownVersion));
        assertEquals(StorageCodec.Disposition.INVALID_SCHEMA,
                assertThrows(StorageCodec.Invalid.class, () -> StorageCodec.decode(unknownVersion)).disposition());
    }

    @Test
    void existingPlannerPublicationAndProviderBudgetRemainCompatible() throws NoSuchMethodException {
        assertEquals(ActivityRuntime.Proposal.class,
                ProductionActivityPlanner.Decision.class.getMethod("proposal").getReturnType());
        assertEquals(Jobs.Change.class, ActivityRuntime.class.getMethod(
                "prepare", ActivityRuntime.Proposal.class, TrustedContext.class).getReturnType());
        assertEquals(2, ConversationProvider.MAX_CONCURRENT);
    }
}
