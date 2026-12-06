package dev.aivillages.core.kernel;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.Path;
import java.util.concurrent.atomic.AtomicInteger;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.ArtifactCompatibilityTest.*;
import static org.junit.jupiter.api.Assertions.*;

/** Kept apart from ArtifactCompatibilityTest, whose case count the frozen save-compatibility gate pins. */
final class ResolvedViewCacheTest {
    @TempDir Path world;

    @Test void resolveAssessesAnArtifactOncePerCatalogAndRuntimeRevision() throws Exception {
        // Running skills resolve their artifact every tick; the assessment only changes with the catalog or runtime.
        var artifact = primitive(); var ref = artifact.descriptor().ref();
        var lookups = new AtomicInteger();
        PrimitiveCatalog counting = (id, v) -> { lookups.incrementAndGet(); return runtime().primitives().find(id, v); };
        try (var store = store(world)) {
            admit(store, artifact);
            store.updateRuntime(runtime(counting));
            int before = lookups.get(); assertTrue(store.resolve(ref).usable());
            int assessment = lookups.get() - before; assertTrue(assessment > 0);
            before = lookups.get();
            for (int tick = 0; tick < 20; tick++) assertTrue(store.resolve(ref).usable());
            assertEquals(0, lookups.get() - before, "unchanged catalog and runtime");
            admit(store, literal(3).skill().artifact());
            before = lookups.get(); assertTrue(store.resolve(ref).usable());
            assertEquals(assessment, lookups.get() - before, "new catalog revision");
            store.updateRuntime(runtime(counting));
            before = lookups.get(); assertTrue(store.resolve(ref).usable());
            assertEquals(assessment, lookups.get() - before, "runtime replacement");
        }
    }
}
