package dev.aivillages.providers;

import dev.aivillages.core.kernel.Generation;
import dev.aivillages.core.kernel.Procedure;
import dev.aivillages.core.kernel.RecipeProduction;
import dev.aivillages.core.kernel.StrictJson;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.IntStream;

/** Request-local opaque choices. There are no actor, world, endpoint, grant or hash fields on the wire. */
final class ProcedureProposal {
    private ProcedureProposal() {}
    private static final List<String> ROLES = List.of("destination", "other");
    private static final List<String> STORES = List.of("source", "destination", "other");

    private static List<String> choices(Generation.Request request) {
        if (request.dependencies().isEmpty() || request.dependencies().size() > 16 || !request.primitives().isEmpty())
            throw new IllegalArgumentException("Missing permitted choices");
        return IntStream.range(0, request.dependencies().size()).mapToObj(i -> "m" + i).toList();
    }

    static String prompt(Generation.Request request) {
        var goal = Procedure.goal(request.capability().id());
        var offered = choices(request);
        var methods = new ArrayList<Map<String, Object>>();
        for (int i = 0; i < offered.size(); i++) {
            var ref = request.dependencies().get(i).ref();
            var recipe = goal.role(ref.capability()).recipe();
            methods.add(Map.of("choice", offered.get(i), "consumes", recipe.input().id(),
                    "requires", recipe.inputPerBatch(), "produces", recipe.output().id(), "yield", recipe.outputPerBatch()));
        }
        var targets = goal.roles().stream().map(r -> Map.of("store", r.target(), "product", r.recipe().output().id(),
                "units", r.units())).toList();
        var supplied = goal.roles().stream().filter(r -> goal.input(r).equals("source"))
                .map(r -> r.recipe().input().id()).toList();
        return StrictJson.canonical(Map.of("goals", targets, "availableAtSource", supplied,
                "methods", methods, "revision", request.role().repair()));
    }

    static Map<String, Object> shape(Generation.Request request) {
        var selection = Map.of("type", "string", "enum", choices(request));
        var from = Map.of("type", "string", "enum", STORES);
        var to = Map.of("type", "string", "enum", ROLES);
        var call = Map.of("type", "object", "additionalProperties", false, "required", List.of("choice", "from", "to"),
                "properties", Map.of("choice", selection, "from", from, "to", to));
        return Map.of("type", "object", "additionalProperties", false, "required", List.of("calls"),
                "properties", Map.of("calls", Map.of("type", "array", "minItems", 2, "maxItems", 2, "items", call)));
    }

    /** Retain every proposed edge and its position. The compiler decides whether they satisfy the request. */
    static String expand(Generation.Request request, Map<String, Object> response) {
        if (!response.keySet().equals(Set.of("calls")) || !(response.get("calls") instanceof List<?> calls)
                || calls.size() != 2) throw new IllegalArgumentException("Invalid procedure");
        var offered = choices(request);
        var refs = new ArrayList<Map<String, Object>>();
        var body = new ArrayList<Map<String, Object>>();
        for (var raw : calls) {
            if (!(raw instanceof Map<?, ?> call) || !call.keySet().equals(Set.of("choice", "from", "to"))
                    || !(call.get("choice") instanceof String choice) || !offered.contains(choice)
                    || !(call.get("from") instanceof String from) || !STORES.contains(from)
                    || !(call.get("to") instanceof String to) || !ROLES.contains(to))
                throw new IllegalArgumentException("Unbound procedure call");
            var ref = request.dependencies().get(offered.indexOf(choice)).ref();
            Map<String, Object> exact = Map.of("capability", ref.capability().name(),
                    "version", ref.capability().version(), "sha256", ref.sha256());
            if (!refs.contains(exact)) refs.add(exact);
            var args = Map.of("actor", Map.of("param", "actor"), "source", Map.of("param", from),
                    "destination", Map.of("param", to), "amount", Map.of("int", RecipeProduction.of(ref.capability()).outputPerBatch()));
            body.add(Map.of("op", "call", "kind", "skill", "ref", exact, "args", args, "into", "output" + body.size()));
        }
        body.add(Map.of("op", "result", "value", Map.of("param", "amount")));
        var id = request.capability().id();
        return StrictJson.canonical(Map.of("schema", 1, "capability", id.name(), "capabilityVersion", id.version(),
                "dependencies", refs, "body", body));
    }
}
