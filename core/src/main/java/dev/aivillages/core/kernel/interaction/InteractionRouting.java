package dev.aivillages.core.kernel.interaction;

import java.util.Objects;
import java.util.function.Supplier;

/** Selects one transport from server-visible addresses before interpreting the utterance. */
public final class InteractionRouting {
    private InteractionRouting() {}

    public enum Route { KERNEL, LEGACY, CLARIFY, UNAVAILABLE }

    public static Route route(int kernelMatches, int legacyMatches) {
        if (kernelMatches < 0 || legacyMatches < 0) throw new IllegalArgumentException("Address counts");
        if (kernelMatches > 1 || legacyMatches > 1 || kernelMatches == 1 && legacyMatches == 1) return Route.CLARIFY;
        if (kernelMatches == 1) return Route.KERNEL;
        return legacyMatches == 1 ? Route.LEGACY : Route.UNAVAILABLE;
    }

    public static String dispatch(Route route, Supplier<String> kernel, Supplier<String> legacy) {
        return switch (Objects.requireNonNull(route)) {
            case KERNEL -> kernel.get();
            case LEGACY -> legacy.get();
            case CLARIFY -> "Choose one address using \"kernel:<citizen ID>\" or \"legacy:<name>\".";
            case UNAVAILABLE -> "Citizen unavailable in your scope.";
        };
    }
}
