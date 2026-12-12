package dev.aivillages.providers;

import dev.aivillages.core.kernel.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static dev.aivillages.core.kernel.Contracts.*;
import static org.junit.jupiter.api.Assertions.*;

final class ProcedureProposalTest {
    private final ActorRef actor = new ActorRef(UUID.randomUUID(), UUID.randomUUID(), "minecraft:overworld");
    private final PrincipalRef principal = new PrincipalRef(UUID.randomUUID());
    private final TrustedContext owner = new TrustedContext(principal, new ScopeRef(UUID.randomUUID(), principal.id()));
    private ContainerRef box(int x) { return new ContainerRef(actor.dimension(), x, 72, 23); }
    private final CapabilityRequest goal = Procedure.request(actor, box(9999), "stick", box(8), "oak_planks", box(2));
    private final ValidatedRequest bound = new ValidatedRequest(goal, owner, new ObservationRef(UUID.randomUUID(), 3, actor.dimension()));
    private static ArtifactDescriptor leaf(CapabilitySpec spec, char hex) {
        var ref = new ArtifactRef(spec.id(), String.valueOf(hex).repeat(64));
        return new ArtifactDescriptor(ref, 1, spec.parameters(), spec.resultType(), spec.effects(), List.of(), List.of());
    }
    private final ArtifactDescriptor first = leaf(OakPlankProduction.SPEC, 'a');
    private final ArtifactDescriptor second = leaf(StickProduction.SPEC, 'b');
    private final ArtifactDescriptor alternative = leaf(OakPlankProduction.SPEC, 'c');
    private final Generation.Request request = new Generation.Request(UUID.randomUUID(), bound,
            Procedure.spec(goal.capability()).orElseThrow(), List.of(), List.of(second, first, alternative),
            Generation.Role.INITIAL, "Meet both output goals");
    private final SkillCompiler compiler = new SkillCompiler(PlanningGoals.catalog(), GatewayPrimitives.instance(),
            ref -> request.dependencies().stream().filter(d -> d.ref().equals(ref)).findFirst());
    private final Map<String,String> one = Map.of("choice","m2","from","source","to","other");
    private final Map<String,String> two = Map.of("choice","m0","from","other","to","destination");

    @Test void wireExposesOnlyPermittedOutcomeFacts() {
        String message = ProcedureProposal.prompt(request) + StrictJson.canonical(ProcedureProposal.shape(request));
        for (var method : request.dependencies()) {
            assertFalse(message.contains(method.ref().sha256()));
            assertFalse(message.contains(method.ref().capability().name()));
        }
        assertFalse(message.contains(actor.citizenId().toString()));
        assertFalse(message.contains(principal.id().toString()));
        assertFalse(message.contains("9999"));
        assertTrue(message.contains("m2"));
    }
    @Test void repairDoesNotForwardDiagnosticContextOrPreviousReferences() {
        var repair = new Generation.Request(UUID.randomUUID(), bound, request.capability(),
                List.of(), request.dependencies(), Generation.Role.REPAIR,
                "internal " + actor.citizenId() + " " + first.ref().sha256() + " " + principal.id());
        assertEquals(ProcedureProposal.prompt(request).replace("\"revision\":false", "\"revision\":true"),
                ProcedureProposal.prompt(repair));
        assertNotEquals(ProcedureProposal.prompt(request), ProcedureProposal.prompt(repair));
    }
    @Test void selectedAlternativeSurvivesAndAnInvalidOrderIsNeverRepairedByTheAdapter() {
        var selected = ProcedureProposal.expand(request, Map.of("calls",List.of(one,two)));
        var compiled = assertInstanceOf(SkillCompiler.Success.class, compiler.compile(selected)).skill();
        assertEquals(Set.of(second.ref(),alternative.ref()), Set.copyOf(compiled.program().dependencies()));
        assertEquals(alternative.ref(), ((SkillIr.Call)compiled.program().body().getFirst()).artifactRef());
        var reversed = ProcedureProposal.expand(request, Map.of("calls",List.of(two,one)));
        assertInstanceOf(SkillCompiler.Failure.class, compiler.compile(reversed));
        var repeated = ProcedureProposal.expand(request, Map.of("calls",List.of(one,one)));
        assertInstanceOf(SkillCompiler.Failure.class, compiler.compile(repeated));
    }
    @Test void rejectsRawIdsUnknownChoicesCodeAndExtraFields() {
        for (String invalid : List.of(first.ref().sha256(), "m3", "m-1", "java.lang.Runtime", ""))
            assertThrows(IllegalArgumentException.class, () -> ProcedureProposal.expand(request, Map.of("calls",
                    List.of(Map.of("choice",invalid,"from","source","to","other"),two))));
        assertThrows(IllegalArgumentException.class, () -> ProcedureProposal.expand(request,
                Map.of("calls",List.of(one,two),"principal",principal.id().toString())));
        assertThrows(IllegalArgumentException.class, () -> ProcedureProposal.expand(request,
                Map.of("calls",List.of(one))));
    }
}
