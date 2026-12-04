package dev.aivillages.fabric;

import java.util.Objects;
import java.util.UUID;
import java.util.function.Consumer;

/**
 * Observable boundaries between native effects, owner journal acknowledgements and participant saves.
 *
 * <p>The release installs no observer, so reaching a point does nothing. A test-only mod may install one
 * observer to witness a boundary on the server thread before the process is stopped there.
 */
public final class NativeCutPoints {
    public enum Point {
        REGISTRATION_BEFORE_MARKER("registration-before-marker"),
        REGISTRATION_MARKER_WRITTEN("registration-marker-written"),
        REGISTRATION_METADATA_ACKNOWLEDGED("registration-metadata-acknowledged"),
        WITHDRAW_BEFORE_MUTATION("withdraw-before-mutation"),
        WITHDRAW_BEFORE_RESULT_WRITE("withdraw-before-result-write"),
        WITHDRAW_RESULT_ACKNOWLEDGED("withdraw-result-acknowledged"),
        DEPOSIT_BEFORE_MUTATION("deposit-before-mutation"),
        DEPOSIT_BEFORE_RESULT_WRITE("deposit-before-result-write"),
        DEPOSIT_RESULT_ACKNOWLEDGED("deposit-result-acknowledged"),
        HANDOFF_BEFORE_MUTATION("handoff-before-mutation"),
        HANDOFF_BEFORE_RESULT_WRITE("handoff-before-result-write"),
        HANDOFF_RESULT_ACKNOWLEDGED("handoff-result-acknowledged"),
        SETTLEMENT_ACKNOWLEDGED("settlement-acknowledged"),
        ASSISTANCE_BEFORE_WAITING_WRITE("assistance-before-waiting-write"),
        ASSISTANCE_BEFORE_QUESTION_DELIVERY("assistance-before-question-delivery"),
        ASSISTANCE_BEFORE_REOBSERVATION("assistance-before-reobservation"),
        ASSISTANCE_CONTINUATION_ACKNOWLEDGED("assistance-continuation-acknowledged");

        private final String wire;

        Point(String wire) { this.wire = wire; }

        public String wire() { return wire; }
    }

    /**
     * One reached boundary.
     *
     * @param subject the original Job, or the storage being registered
     * @param attempt the original attempt, or null outside an attempt
     * @param generation the original Job generation, or the registered storage generation
     */
    public record Cut(Point point, UUID subject, UUID attempt, long generation) {
        public Cut {
            Objects.requireNonNull(point);
            Objects.requireNonNull(subject);
        }
    }

    private static volatile Consumer<Cut> observer;

    private NativeCutPoints() { }

    /** Installs the single process observer. A second installation is refused. */
    public static synchronized void observe(Consumer<Cut> next) {
        Objects.requireNonNull(next);
        if (observer != null) throw new IllegalStateException("Native cut observer already installed");
        observer = next;
    }

    public static void reach(Point point, UUID subject, UUID attempt, long generation) {
        var current = observer;
        if (current != null) current.accept(new Cut(point, subject, attempt, generation));
    }
}
