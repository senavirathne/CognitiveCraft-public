package dev.aivillages.fabric.storage;

import dev.aivillages.core.kernel.Contracts.PrincipalRef;
import dev.aivillages.core.kernel.Contracts.ScopeRef;
import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.storage.StorageBindingRules;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import java.util.UUID;
import org.junit.jupiter.api.Test;

import static dev.aivillages.fabric.storage.StorageRegistrationConfirmation.Disposition.*;
import static org.junit.jupiter.api.Assertions.*;

final class StorageRegistrationCommandTest {
    private final ScopeRef scope = new ScopeRef(UUID.randomUUID(), UUID.randomUUID());
    private final TrustedContext owner = new TrustedContext(new PrincipalRef(UUID.randomUUID()), scope);
    private final StorageRegistrationConfirmation<String> selections = new StorageRegistrationConfirmation<>();
    private final StorageRegistrationConfirmation.Draft draft = new StorageRegistrationConfirmation.Draft(
            "Cafe\u0301 /say inert", new Owner(OwnerKind.PLAYER, owner.principal().id()), "Alice", Role.MATERIALS, false);

    @Test void summaryRequiresSeparateSingleUseConfirmation() {
        var offer = selections.offer(owner, draft, "server chest instance", StorageBindingRules.DOUBLE, 100);
        assertTrue(offer.summary().contains("type=double chest label=[Café /say inert] owner=[Alice] role=MATERIALS access=PRIVATE"));
        assertTrue(offer.summary().endsWith("/aivillage kernel storage confirm " + offer.id()));
        assertFalse(offer.summary().contains("server chest instance"));
        assertEquals(REFUSED, selections.confirm(owner, UUID.randomUUID(), 100).disposition());
        var confirmed = selections.confirm(owner, offer.id(), 139);
        assertEquals(CONFIRMED, confirmed.disposition());
        assertEquals("server chest instance", confirmed.offer().target());
        assertEquals(REFUSED, selections.confirm(owner, offer.id(), 139).disposition());
    }

    @Test void expiredForeignAndOtherScopeWitnessesCannotConfirm() {
        var offer = selections.offer(owner, draft, "initial", StorageBindingRules.BARREL, 100);
        var foreign = new TrustedContext(new PrincipalRef(UUID.randomUUID()), scope);
        var otherDomain = new TrustedContext(owner.principal(), new ScopeRef(scope.worldId(), UUID.randomUUID()));
        var otherWorld = new TrustedContext(owner.principal(), new ScopeRef(UUID.randomUUID(), scope.domainId()));
        assertEquals(REFUSED, selections.confirm(foreign, offer.id(), 100).disposition());
        assertEquals(REFUSED, selections.confirm(otherDomain, offer.id(), 100).disposition());
        assertEquals(REFUSED, selections.confirm(otherWorld, offer.id(), 100).disposition());
        assertEquals(REFUSED, selections.confirm(owner, offer.id(), 99).disposition());
        assertEquals(REFRESH_REQUIRED, selections.confirm(owner, offer.id(), 140).disposition());
        var refresh = selections.offer(owner, draft, "recaptured", StorageBindingRules.BARREL, 140);
        assertNotEquals(offer.id(), refresh.id());
        assertEquals(REFUSED, selections.confirm(owner, offer.id(), 140).disposition());
        assertEquals("recaptured", selections.confirm(owner, refresh.id(), 141).offer().target());
    }
}
