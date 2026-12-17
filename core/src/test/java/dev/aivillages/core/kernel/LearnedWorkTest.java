package dev.aivillages.core.kernel;

import java.util.Set;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.Contracts.*;
import static org.junit.jupiter.api.Assertions.*;

class LearnedWorkTest {
    private final ActorRef actor = JobLifecycleStoreTest.actor();
    private ContainerRef store(int x) { return new ContainerRef(actor.dimension(), x, 20, 3); }

    @Test void discoveryAndBindingUseLiveEligibilityAndMaterialOrder() {
        for (String product : Set.of("crafting_table", "stick")) {
            var request = Procedure.request(actor, store(1), product, store(3), "oak_planks", store(2));
            var ref = new ArtifactRef(request.capability(), "c".repeat(64));
            var known = Set.of(ref);
            assertTrue(LearnedWork.choices(known, r -> false, k -> true).isEmpty());
            assertTrue(LearnedWork.choices(known, r -> true, "minecraft:oak_planks"::equals).isEmpty());
            var row = LearnedWork.choices(known, ref::equals, k -> true).get("oak_planks-"+product+"-cccccccccccc");
            assertEquals(request, row.bind(actor, "from 1 20 3 to 2 20 3 and 3 20 3"));
            for (String invalid : Set.of("", "from 1 20 3 to 2 20 3", "from 1 20 3 to 2 20 3 and 1 20 3",
                    "from 1 20 3 to 2 20 3 and 3 20 3 now"))
                assertThrows(IllegalArgumentException.class, () -> row.bind(actor, invalid));
        }
    }

    @Test void legacyOneBatchAndAmbiguousLabels() {
        var ref = new ArtifactRef(OakPlankProduction.ID, "a".repeat(64));
        var other = new ArtifactRef(ref.capability(), "a".repeat(63)+"b");
        assertTrue(LearnedWork.choices(Set.of(ref, other), r -> true, k -> true).isEmpty());
        var row = LearnedWork.choices(Set.of(ref), r -> true, k -> true).get("oak_planks-aaaaaaaaaaaa");
        assertEquals(new IntValue(4), row.bind(actor, "from 1 20 3 to 2 20 3").arguments().get("amount"));
    }
}
