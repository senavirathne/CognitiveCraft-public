package dev.aivillages.core.kernel.interaction;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class InteractionRoutingTest {
    @Test void dispatchesExactlyOneAuthorisedRouteAndClarifiesAmbiguity() {
        var kernel = new AtomicInteger();
        var legacy = new AtomicInteger();
        java.util.function.Supplier<String> kernelRoute = () -> "kernel " + kernel.incrementAndGet();
        java.util.function.Supplier<String> legacyRoute = () -> "legacy " + legacy.incrementAndGet();
        assertEquals("kernel 1", InteractionRouting.dispatch(InteractionRouting.route(1, 0), kernelRoute, legacyRoute));
        assertEquals("legacy 1", InteractionRouting.dispatch(InteractionRouting.route(0, 1), kernelRoute, legacyRoute));
        for (var ambiguity : new int[][] {{1,1}, {2,0}, {0,2}})
            assertTrue(InteractionRouting.dispatch(InteractionRouting.route(ambiguity[0], ambiguity[1]),
                    kernelRoute, legacyRoute).startsWith("Choose one address"));
        assertEquals(1, kernel.get());
        assertEquals(1, legacy.get());
    }

    @Test void rejectsInjectedAuthorityExecutableTextAndAChangedAction() {
        var key = new ConversationContext.SessionKey(UUID.randomUUID(), UUID.randomUUID(), UUID.randomUUID());
        var transport = new CandidateValidator.Transport(key, UUID.randomUUID(), 1, "come here", null, null);
        var honest = IntentParser.extract(transport).draft();
        var validator = new CandidateValidator();
        assertInstanceOf(CandidateValidator.Candidate.class, validator.validate(honest, transport));
        for (var json : new String[] {
                honest.json().replace("\"action\":\"COME\"", "\"action\":\"STOP\""),
                honest.json().replace("\"action\":\"COME\"", "\"action\":\"COME\",\"command\":\"op PlayerB\""),
                honest.json().replace("\"action\":\"COME\"", "\"action\":\"COME\",\"principal\":\"" + UUID.randomUUID() + "\"")}) {
            assertInstanceOf(CandidateValidator.Clarify.class,
                    validator.validate(new CandidateValidator.Draft(key, transport.messageId(), json, honest.spans()), transport));
        }
        var foreign = new ConversationContext.SessionKey(key.world(), UUID.randomUUID(), key.citizen());
        assertInstanceOf(CandidateValidator.Clarify.class, validator.validate(
                new CandidateValidator.Draft(foreign, transport.messageId(), honest.json(), Map.of()), transport));
    }
}
