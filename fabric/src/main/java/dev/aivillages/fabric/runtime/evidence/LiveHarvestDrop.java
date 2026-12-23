package dev.aivillages.fabric.runtime.evidence;

import java.util.UUID;
import java.util.function.BooleanSupplier;

/** Original crop output with a descriptive origin and a separate process-local live owner. */
public interface LiveHarvestDrop {
    void cognitivecraft$liveCustody(UUID origin,BooleanSupplier owner);
    /** A loose stack cannot be a player toss or a reserved harvest, even if the thrower disconnected. */
    boolean cognitivecraft$unclaimed();
    boolean cognitivecraft$blocksNativePickup(UUID actor);
}
