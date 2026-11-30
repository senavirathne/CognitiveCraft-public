package dev.aivillages.fabric.storage;

import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.storage.StorageBindingRules;
import dev.aivillages.core.kernel.storage.StorageRegistry;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

/** One bounded, single-use confirmation per principal. The target remains server-local. */
final class StorageRegistrationConfirmation<T> {
    static final int LIFETIME = 40;
    private static final int MAX_REQUESTS = 128;

    enum Disposition { CONFIRMED, REFRESH_REQUIRED, REFUSED }

    record Draft(String label, Owner owner, String ownerLabel, Role role, boolean assignOwnerRole) {
        Draft { label = StorageRegistry.label(label); }
    }

    record Offer<T>(UUID id, TrustedContext scope, Draft draft, T target, String adapter,
                    long revision, long captured, long expires) {
        String summary() {
            String type = switch (adapter) {
                case StorageBindingRules.SINGLE -> "chest";
                case StorageBindingRules.DOUBLE -> "double chest";
                case StorageBindingRules.BARREL -> "barrel";
                default -> throw new IllegalStateException("Unsupported storage type");
            };
            return "Storage selection=" + id + " type=" + type + " label=[" + draft.label()
                    + "] owner=[" + draft.ownerLabel() + "] role=" + draft.role() + " access=PRIVATE"
                    + (draft.assignOwnerRole() ? " (assign owner role)" : "")
                    + ". Confirm with /aivillage kernel storage confirm " + id;
        }
    }

    record Result<T>(Disposition disposition, Offer<T> offer) { }

    private final Map<UUID, Offer<T>> offers = new HashMap<>();
    private long revision;

    Offer<T> offer(TrustedContext scope, Draft draft, T target, String adapter, long tick) {
        UUID principal = scope.principal().id();
        if (offers.size() >= MAX_REQUESTS && !offers.containsKey(principal)) {
            offers.values().removeIf(offer -> tick >= offer.expires());
            if (offers.size() >= MAX_REQUESTS) throw new IllegalStateException("Storage confirmation queue is full");
        }
        var offer = new Offer<>(UUID.randomUUID(), scope, draft, target, adapter,
                Math.incrementExact(revision), tick, Math.addExact(tick, LIFETIME));
        revision = offer.revision();
        offers.put(principal, offer);
        return offer;
    }

    Result<T> confirm(TrustedContext scope, UUID token, long tick) {
        UUID principal = scope.principal().id();
        var offer = offers.get(principal);
        if (offer == null || !offer.id().equals(token) || !offer.scope().equals(scope) || tick < offer.captured())
            return new Result<>(Disposition.REFUSED, null);
        offers.remove(principal);
        return new Result<>(tick >= offer.expires() ? Disposition.REFRESH_REQUIRED : Disposition.CONFIRMED, offer);
    }

    void clear() { offers.clear(); }
}
