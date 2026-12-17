package dev.aivillages.core.kernel;

import java.util.*;
import java.util.function.Predicate;
import static dev.aivillages.core.kernel.Contracts.*;

/** One batch, with destinations in material-flow order. A label is never a grant. */
public final class LearnedWork {
    private LearnedWork() {}

    public record Choice(ArtifactRef method, List<String> outputs) {
        public Choice { outputs = List.copyOf(outputs); }
        public String label() {
            return String.join("-", outputs) + "-" + method.sha256().substring(0, 12);
        }
        public CapabilityRequest bind(ActorRef actor, String bindings) {
            String[] fields = bindings.strip().split(" +");
            if (fields.length != 4 * (1 + outputs.size()) || !fields[0].equals("from")
                    || !fields[4].equals("to") || (outputs.size() == 2 && !fields[8].equals("and")))
                throw new IllegalArgumentException("Expected one position per store");
            var source = position(actor, fields, 1);
            var target = position(actor, fields, 5);
            if (outputs.size() == 2) {
                var request = Procedure.request(actor, source, outputs.getFirst(), target,
                        outputs.getLast(), position(actor, fields, 9));
                if (!method.capability().equals(request.capability())) throw new IllegalArgumentException("Wrong goal");
                return request;
            }
            if (source.equals(target)) throw new IllegalArgumentException("Choose distinct stores");
            var recipe = RecipeProduction.of(method.capability());
            return new CapabilityRequest(method.capability(), Map.of("actor", new ActorValue(actor),
                    "amount", new IntValue(recipe.outputPerBatch()), "source", new ContainerValue(source),
                    "destination", new ContainerValue(target)));
        }
    }

    private static ContainerRef position(ActorRef actor, String[] fields, int index) {
        return new ContainerRef(actor.dimension(), Integer.parseInt(fields[index]),
                Integer.parseInt(fields[index + 1]), Integer.parseInt(fields[index + 2]));
    }

    private static List<RecipeProduction.Definition> products(CapabilityId id) {
        if (Procedure.is(id)) {
            var pair = Procedure.goal(id);
            return (pair.left().supplies(pair.right()) ? pair.roles() : pair.roles().reversed())
                    .stream().map(Procedure.Role::recipe).toList();
        }
        if (!RecipeProduction.is(id)) return List.of();
        var recipe = RecipeProduction.of(id);
        return recipe.spec().parameters().size() == 4 && recipe.totalInputs() == recipe.inputPerBatch()
                ? List.of(recipe) : List.of();
    }

    /** Fail closed on ambiguous prefixes. Resolve a fresh view for every completion and submission. */
    public static Map<String,Choice> choices(Set<ArtifactRef> known, Predicate<ArtifactRef> allowed,
                                             Predicate<String> installed) {
        var choices = new TreeMap<String,Choice>();
        var collisions = new HashSet<String>();
        for (var ref : known) {
            if (!allowed.test(ref)) continue;
            var recipes = products(ref.capability());
            if (recipes.isEmpty() || !recipes.stream().allMatch(r -> installed.test(r.recipe()))) continue;
            var row = new Choice(ref, recipes.stream().map(r -> r.output().id().substring("minecraft:".length())).toList());
            if (choices.putIfAbsent(row.label(), row) != null) collisions.add(row.label());
        }
        collisions.forEach(choices::remove);
        return Collections.unmodifiableMap(choices);
    }
}
