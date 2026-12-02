package dev.aivillages.core.kernel;

import dev.aivillages.core.kernel.logistics.MobilityPolicy;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import static dev.aivillages.core.kernel.Contracts.*;

/** Stored request bound to exact, independently revalidated native identities. */
public record LogisticsInvocation(Mode mode, long actorGeneration, int maxTicks, Target captured, Endpoint source,
        Endpoint destination, ActorRef recipient, long recipientGeneration, String item, String fingerprint) implements Value {
    public enum Mode {
        COME("come"), FOLLOW("follow"), TRANSFER_EXISTING("transfer_existing"), HANDOFF("handoff");
        private final CapabilitySpec spec;
        Mode(String name) {
            Set<Effect> effects = name.equals("come") || name.equals("follow")
                    ? Set.of(Effect.MOVE) : Set.of(Effect.MOVE, Effect.WITHDRAW, Effect.TRANSFER);
            spec = new CapabilitySpec(new CapabilityId("cognitivecraft:" + name, 1), List.of(
                    new Parameter("actor", Type.ACTOR, 0, 0), new Parameter("amount", Type.INT, 1, 64),
                    new Parameter("logistics", Type.LOGISTICS, 0, 0)), Type.BOOL, effects, Completion.NATIVE_LOGISTICS_SERVICE);
        }
        public CapabilitySpec spec() { return spec; }
        public boolean movesOnly() { return this == COME || this == FOLLOW; }
    }
    public record Endpoint(UUID storage, long generation) {
        public Endpoint {
            Objects.requireNonNull(storage);
            if (generation < 1) throw new IllegalArgumentException("Storage generation");
        }
    }
    public record Target(long x, long y, long z) {
        public Target { new MobilityPolicy.Point("minecraft:overworld", x / 1000.0, y / 1000.0, z / 1000.0); }
        public MobilityPolicy.Point point(String dimension) { return new MobilityPolicy.Point(dimension, x / 1000.0, y / 1000.0, z / 1000.0); }
    }
    public LogisticsInvocation {
        Objects.requireNonNull(mode);
        if (actorGeneration < 1 || maxTicks < 1 || maxTicks > (mode == Mode.COME ? 600 : 1200)
                || (captured != null) != (mode == Mode.COME && destination == null)
                || mode == Mode.TRANSFER_EXISTING && destination == null
                || mode != Mode.TRANSFER_EXISTING && mode != Mode.COME && destination != null
                || (mode == Mode.HANDOFF) != (recipient != null) || (recipientGeneration > 0) != (mode == Mode.HANDOFF)
                || recipientGeneration < 0 || mode == Mode.TRANSFER_EXISTING && source == null
                || mode.movesOnly() && (source != null || item != null || fingerprint != null)
                || source != null && destination != null && source.storage.equals(destination.storage)
                || !mode.movesOnly() && (item == null || !item.matches("[a-z0-9_.-]+:[a-z0-9_/.-]{1,96}")
                    || fingerprint == null || !fingerprint.matches("[a-f0-9]{64}")))
            throw new IllegalArgumentException("Invalid logistics invocation");
    }
    @Override public Type type() { return Type.LOGISTICS; }
    public CapabilityRequest request(ActorRef actor, int quantity) {
        return new CapabilityRequest(mode.spec().id(), Map.of(
                "actor", new ActorValue(actor), "amount", new IntValue(quantity), "logistics", this));
    }
    public static LogisticsInvocation of(CapabilityRequest request) {
        return request.arguments().get("logistics") instanceof LogisticsInvocation value ? value : null;
    }
    public static boolean registered(CapabilityId id) { return spec(id).isPresent(); }
    public static Optional<CapabilitySpec> spec(CapabilityId id) {
        for (Mode mode : Mode.values()) if (mode.spec().id().equals(id)) return Optional.of(mode.spec());
        return Optional.empty();
    }
    public static CapabilityCatalog catalog(CapabilityCatalog prior) { return id -> spec(id).or(() -> prior.find(id)); }
    public static boolean valid(CapabilityRequest request) {
        if (!request.arguments().keySet().equals(Set.of("actor", "amount", "logistics")) || request.heldTable()
                || !(request.arguments().get("logistics") instanceof LogisticsInvocation log)
                || !(request.arguments().get("actor") instanceof ActorValue actor)
                || !(request.arguments().get("amount") instanceof IntValue amount)
                || !request.capability().equals(log.mode.spec().id()) || amount.value() < 1 || amount.value() > 64)
            return false;
        return (!log.mode.movesOnly() || amount.value() == 1) && (log.recipient == null
                || !log.recipient.citizenId().equals(actor.value().citizenId())
                    && !log.recipient.entityId().equals(actor.value().entityId())
                    && log.recipient.dimension().equals(actor.value().dimension()));
    }
    Map<String,Object> fields() {
        var data = new LinkedHashMap<String,Object>();
        data.put("type", type().name());
        data.put("version", 1L);
        data.put("mode", mode.name());
        data.put("actorGeneration", actorGeneration);
        data.put("maxTicks", (long) maxTicks);
        if (captured != null) data.put("captured", Map.of("x", captured.x, "y", captured.y, "z", captured.z));
        if (source != null) data.put("source", endpoint(source));
        if (destination != null) data.put("destination", endpoint(destination));
        if (recipient != null) data.put("recipient", Map.of("citizen", recipient.citizenId().toString(),
                "entity", recipient.entityId().toString(), "dimension", recipient.dimension()));
        data.put("recipientGeneration", recipientGeneration);
        if (item != null) data.put("item", item);
        if (fingerprint != null) data.put("fingerprint", fingerprint);
        return data;
    }
    private static Object endpoint(Endpoint ref) {
        return Map.of("storage", ref.storage.toString(), "generation", ref.generation);
    }
    static LogisticsInvocation read(Map<String,Object> row) throws StrictJson.Invalid {
        if (Outcomes.number(row, "version", "$") != 1) throw new StrictJson.Invalid("$.version", "UNKNOWN_LOGISTICS_VERSION");
        var mode = Mode.valueOf(Outcomes.string(row, "mode", "$"));
        var required = new java.util.ArrayList<>(List.of("type", "version", "mode", "actorGeneration", "maxTicks", "recipientGeneration"));
        if (mode == Mode.COME) required.add(row.containsKey("destination") ? "destination" : "captured");
        if (!mode.movesOnly()) required.addAll(List.of("item", "fingerprint"));
        if (mode == Mode.TRANSFER_EXISTING) required.addAll(List.of("source", "destination"));
        if (mode == Mode.HANDOFF) {
            required.add("recipient");
            if (row.containsKey("source")) required.add("source");
        }
        Outcomes.exact(row, required.toArray(String[]::new));
        Target target = null;
        if (row.get("captured") != null) {
            var data = Outcomes.object(row, "captured", "$");
            Outcomes.exact(data, "x", "y", "z");
            target = new Target(Outcomes.number(data, "x", "$"), Outcomes.number(data, "y", "$"), Outcomes.number(data, "z", "$"));
        }
        ActorRef recipient = null;
        if (row.get("recipient") != null) {
            var data = Outcomes.object(row, "recipient", "$");
            Outcomes.exact(data, "citizen", "entity", "dimension");
            recipient = new ActorRef(id(data, "citizen"), id(data, "entity"), Outcomes.string(data, "dimension", "$"));
        }
        return new LogisticsInvocation(mode,
                Outcomes.number(row, "actorGeneration", "$"), Math.toIntExact(Outcomes.number(row, "maxTicks", "$")),
                target, readEndpoint(row, "source"), readEndpoint(row, "destination"), recipient,
                Outcomes.number(row, "recipientGeneration", "$"),
                row.get("item") == null ? null : Outcomes.string(row, "item", "$"),
                row.get("fingerprint") == null ? null : Outcomes.string(row, "fingerprint", "$"));
    }
    private static Endpoint readEndpoint(Map<String,Object> row, String key) throws StrictJson.Invalid {
        if (row.get(key) == null) return null;
        var data = Outcomes.object(row, key, "$");
        Outcomes.exact(data, "storage", "generation");
        return new Endpoint(id(data, "storage"), Outcomes.number(data, "generation", "$"));
    }
    private static UUID id(Map<String,Object> row, String key) throws StrictJson.Invalid {
        String text = Outcomes.string(row, key, "$");
        UUID value = UUID.fromString(text);
        if (!value.toString().equals(text)) throw new IllegalArgumentException("Canonical logistics identity");
        return value;
    }
}
