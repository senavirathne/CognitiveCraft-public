package dev.aivillages.fabric.storage;

import dev.aivillages.fabric.NativeCutPoints;
import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.Contracts.ContainerRef;
import dev.aivillages.core.kernel.interaction.AssistanceRuntimeAdapter.Source;
import net.minecraft.core.BlockPos;
import net.minecraft.world.entity.npc.villager.Villager;
import dev.aivillages.core.kernel.RetentionFileOwner;
import dev.aivillages.core.kernel.RetentionRoots;
import dev.aivillages.core.kernel.WorldRetentionManager;
import dev.aivillages.core.kernel.storage.OrganizationMembershipPort;
import dev.aivillages.core.kernel.storage.StorageAccessPolicy;
import dev.aivillages.core.kernel.storage.StorageBindingRules;
import dev.aivillages.core.kernel.storage.StorageBindingRules.Binding;
import dev.aivillages.core.kernel.storage.StorageMetadataStore;
import dev.aivillages.core.kernel.storage.StorageRegistry;
import dev.aivillages.core.kernel.storage.StorageRegistry.Action;
import dev.aivillages.core.kernel.storage.StorageRegistry.Caller;
import dev.aivillages.core.kernel.storage.StorageRegistry.Grant;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Record;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.core.kernel.storage.StorageRegistry.RoleKey;
import dev.aivillages.core.kernel.storage.StorageVisibility;
import dev.aivillages.core.kernel.storage.StorageResolution;
import dev.aivillages.core.kernel.storage.StorageResolver;
import dev.aivillages.core.kernel.storage.contract.StorageCodec;
import java.util.ArrayList;
import java.util.Iterator;
import net.minecraft.world.item.ItemStack;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiFunction;
import java.util.function.BiPredicate;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import java.util.function.Function;
import java.util.function.Supplier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;

import static dev.aivillages.core.kernel.storage.StorageMetadataStore.Status.ACKNOWLEDGED;
import static dev.aivillages.fabric.storage.StorageRegistrationConfirmation.Disposition.REFRESH_REQUIRED;
import static dev.aivillages.fabric.storage.StorageRegistrationConfirmation.Disposition.REFUSED;

/** A server-composed owner for coordinate-free registration and storage metadata administration. */
public final class StorageRegistration implements AutoCloseable {
    private static final String OWNER_ID = "storage-metadata";
    private static final Path RELATIVE_PATH = Path.of("data", "cognitivecraft", "storage", "v1");
    private static final WorldRetentionManager.Category CATEGORY = WorldRetentionManager.Category.EVIDENCE;
    private static final Set<Permission> SHAREABLE = Set.of(Permission.INSPECT, Permission.DEPOSIT, Permission.WITHDRAW);
    private static final long AUTHORITY_WAIT_MS = 1000;

    /** Runs during A's world opening, before its retention inventory is exposed. */
    public static CompletionStage<StorageMetadataStore> open(Path worldPath, UUID world, boolean enabled,
            WorldRetentionManager retention, RetentionRoots roots) {
        Path directory = worldPath.resolve(RELATIVE_PATH);
        boolean exists = Files.exists(directory, LinkOption.NOFOLLOW_LINKS);
        if (!enabled && !exists) return null;
        var opened = new AtomicReference<StorageMetadataStore>();
        retention.register(new RetentionFileOwner(OWNER_ID, directory, CATEGORY,
                () -> opened.get() == null ? 0 : opened.get().snapshot().revision(),
                () -> {
                    var store = opened.get();
                    if (store == null) return 0;
                    var snapshot = store.snapshot();
                    return (long) snapshot.records().size() + snapshot.assignments().size();
                }, 5));
        roots.publishNext(OWNER_ID, Set.of(
                new WorldRetentionManager.Key(OWNER_ID, "records"),
                new WorldRetentionManager.Key(OWNER_ID, "file:" + StorageMetadataStore.CURRENT),
                new WorldRetentionManager.Key(OWNER_ID, "file:" + StorageMetadataStore.PREVIOUS),
                new WorldRetentionManager.Key(OWNER_ID, "file:" + StorageMetadataStore.PENDING),
                new WorldRetentionManager.Key(OWNER_ID, "file:" + StorageMetadataStore.PREVIOUS_PENDING)), true);
        if (!enabled) return null;
        return StorageMetadataStore.openRetained(directory, world, !exists, (bytes, records) -> admitted(
                () -> retention.assessReplacement(OWNER_ID, CATEGORY, new WorldRetentionManager.Amount(bytes, records)).status(),
                System::nanoTime,
                () -> { try { Thread.sleep(50); } catch (InterruptedException stop) { Thread.currentThread().interrupt(); } }))
                .thenApply(store -> {
            opened.set(store);
            return store;
        });
    }

    static final long ADMISSION_WINDOW_NANOS = java.util.concurrent.TimeUnit.SECONDS.toNanos(5);

    /**
     * World opening publishes other owners concurrently, which invalidates a scan. An invalidated scan is
     * retried until the window ends, so a slow opening is waited for; a reached limit is final.
     */
    static boolean admitted(java.util.function.Supplier<WorldRetentionManager.Capacity> assess,
            java.util.function.LongSupplier nanoTime, Runnable pause) {
        long deadline = nanoTime.getAsLong() + ADMISSION_WINDOW_NANOS;
        while (true) {
            var status = assess.get();
            if (status != WorldRetentionManager.Capacity.STORAGE_UNAVAILABLE) return status == WorldRetentionManager.Capacity.AVAILABLE;
            if (nanoTime.getAsLong() >= deadline) return false;
            pause.run();
        }
    }

    public enum Type { CHEST, BARREL, ANY }
    private record Actor(ServerPlayer player, TrustedContext scope, Caller caller) { }
    private record NativeAccess(ServerPlayer player, Set<UUID> storage) { }

    private final MinecraftServer server;
    private final StorageMetadataStore store;
    private final Function<ServerPlayer, TrustedContext> contexts;
    private final BiPredicate<TrustedContext, Owner> controls;
    private final BiFunction<TrustedContext, Owner, String> ownerNames;
    private final OrganizationMembershipPort memberships;
    private final Map<ServerLevel, StorageIncarnationAdapter> adapters = new HashMap<>();
    private final StorageRegistrationConfirmation<StorageSelection> confirmations = new StorageRegistrationConfirmation<>();
    private final UUID epoch = UUID.randomUUID();
    private NativeAccess nativeAccess;
    private boolean writing;
    private volatile boolean closed;

    public StorageRegistration(MinecraftServer server, StorageMetadataStore store,
            Function<ServerPlayer, TrustedContext> contexts, BiPredicate<TrustedContext, Owner> controls,
            BiFunction<TrustedContext, Owner, String> ownerNames, OrganizationMembershipPort memberships) {
        this.server = server;
        this.store = store;
        this.contexts = contexts;
        this.controls = controls;
        this.ownerNames = ownerNames;
        this.memberships = memberships;
        for (var level : server.getAllLevels()) adapter(level);
    }

    /** Detect a provisioned directory even when opted out so A continues accounting for its files. */
    public static boolean needsRetentionOwner(Path worldPath, boolean enabled) {
        return enabled || Files.exists(worldPath.resolve(RELATIVE_PATH), LinkOption.NOFOLLOW_LINKS);
    }

    public String propose(ServerPlayer player, Type type, String label, Owner beneficiary, Role role, boolean assignOwnerRole) {
        return offerRegistration(player, type, label, beneficiary, role, assignOwnerRole).text();
    }

    public record RegistrationOffer(UUID id, String text) {}

    public RegistrationOffer offerRegistration(ServerPlayer player, Type type, String label, Owner beneficiary, Role role,
                                                boolean assignOwnerRole) {
        var actor = actor(player);
        Owner owner = beneficiary == null ? new Owner(OwnerKind.PLAYER, actor.caller().principal()) : beneficiary;
        if (!controls.test(actor.scope(), owner)) throw new SecurityException("Storage owner control required");
        var draft = new StorageRegistrationConfirmation.Draft(label, owner, ownerName(actor, owner), role, assignOwnerRole);
        var selection = selectable(actor, draft);
        boolean barrel = selection.adapter().equals(StorageBindingRules.BARREL);
        if (type != Type.ANY && barrel != (type == Type.BARREL))
            throw new IllegalArgumentException("Selected block does not match the requested storage type");
        return offer(actor, draft, selection);
    }

    public String confirm(ServerPlayer player, UUID token, Consumer<String> result) {
        writable();
        var actor = actor(player);
        var checked = confirmations.confirm(actor.scope(), token, tick());
        if (checked.disposition() == REFUSED) throw new SecurityException("Storage confirmation unavailable");
        var offer = checked.offer();
        var current = selectable(actor, offer.draft());
        if (checked.disposition() == REFRESH_REQUIRED) {
            if (!current.adapter().equals(offer.adapter()))
                throw new SecurityException("Storage selection expired and the type changed. Select again.");
            return "Storage selection expired. " + offer(actor, offer.draft(), current).text();
        }
        if (!offer.target().matches(current)) throw new SecurityException("Storage selection changed. Select again.");
        // Both checks use the current authenticated caller. The display token never enters the metadata journal.
        var registration = new Registration(actor, offer);
        var snapshot = store.snapshot();
        begin(() -> registration.registry.registerMetadata(actor.caller(), snapshot.revision(), offer.draft().owner(),
                offer.draft().label(), offer.adapter(), Set.of(offer.draft().role()), List.of())
                .thenComposeAsync(registration::prepare, server)
                .thenComposeAsync(registration::writeMarker, server)
                .thenApplyAsync(registration::report, server), actor, result);
        return "Storage registration pending";
    }

    public String inspect(ServerPlayer player, UUID storage) {
        var actor = actor(player);
        var snapshot = store.snapshot();
        var row = snapshot.records().get(storage);
        if (row == null || row.state() == StorageRegistry.State.TOMBSTONED) return "Storage unavailable";
        boolean admin = controls.test(actor.scope(), row.owner());
        if (!admin && (row.acl().stream().noneMatch(grant -> grant.permissions().contains(Permission.INSPECT))
                || !inspectPermission(actor, row, snapshot))) return "Storage unavailable";
        boolean live = !admin || live(actor, row);
        if (snapshot != store.snapshot()) return "Storage unavailable";
        return "Storage inspected=" + storage + " label=[" + row.label() + "] adapter=" + row.adapterId()
                + " state=" + (live ? "VERIFIED_LIVE" : "UNVERIFIED") + " revision=" + row.revision()
                + " generation=" + row.generation() + " acl_revision=" + row.aclRevision();
    }

    public String rename(ServerPlayer player, UUID storage, String label, Consumer<String> result) {
        return mutate(player, storage, Action.RENAME, null, result, (reg, caller, snapshot, row) ->
                reg.rename(caller, snapshot.revision(), storage, row.revision(), label));
    }

    public String assign(ServerPlayer player, UUID storage, Owner beneficiary, Role role, Consumer<String> result) {
        var key = new RoleKey(beneficiary, role);
        return mutate(player, storage, Action.ASSIGN, beneficiary, result, (reg, caller, snapshot, row) -> {
            var old = snapshot.assignments().get(key);
            return reg.assignRole(caller, snapshot.revision(), beneficiary, role, storage, old == null ? -1 : old.revision());
        });
    }

    public String share(ServerPlayer player, UUID storage, Owner subject, Permission permission,
                        boolean revoke, Consumer<String> result) {
        if (!SHAREABLE.contains(permission)) throw new IllegalArgumentException("Choose inspect, deposit or withdraw");
        var permissions = Set.of(permission);
        return mutate(player, storage, revoke ? Action.REVOKE : Action.GRANT, null, result,
                (reg, caller, snapshot, row) -> revoke
                        ? reg.revoke(caller, snapshot.revision(), storage, row.revision(), subject, permissions)
                        : reg.grant(caller, snapshot.revision(), storage, row.revision(), new Grant(subject, permissions)));
    }

    /** The current server ray and native incarnation, scoped to this connection. */
    public final class ConversationSelection {
        private final Actor actor;
        private final StorageSelection selection;
        private final UUID storage;
        private final UUID id = UUID.randomUUID();

        private ConversationSelection(Actor actor) {
            this.actor = actor;
            var identities = adapter(actor.player().level());
            identities.updateMetadata(store.snapshot());
            selection = StorageSelection.capture(actor.player(), identities);
            storage = identities.registeredAt(selection.selected());
        }

        public UUID id() { return id; }

        public String containerType() {
            return selection.adapter().equals(StorageBindingRules.BARREL) ? "BARREL" : "CHEST";
        }

        private boolean matches(Actor caller, Object token) {
            if (!id.toString().equals(token) || caller.player() != actor.player() || !caller.scope().equals(actor.scope())) return false;
            try {
                return current(actor) && selection.matches(StorageSelection.capture(actor.player(), adapter(selection.level())));
            } catch (SecurityException | IllegalStateException | IllegalArgumentException unavailable) {
                return false;
            }
        }
    }

    public ConversationSelection conversationSelection(ServerPlayer player) { return new ConversationSelection(actor(player)); }

    /** Internal resolver result. Labels and storage IDs are never enumerated to an unauthorized principal. */
    public record ConversationEndpoint(Record record, Binding binding) {
        public UUID storage() { return binding.storage(); }
    }

    public final class ConversationQuery {
        private final Actor caller;
        private final Villager carrier;
        private final UUID citizen;
        private final Permission permission;
        private final ItemStack item;
        private final boolean admin;
        private final ConversationSelection selection;
        private final Map<String,Object> selector;
        private final StorageRegistry.Snapshot snapshot;
        private final StorageIncarnationAdapter identities;
        private final long topologyRevision;
        private final long expires;
        private final double anchorX, anchorY, anchorZ;
        private final Iterator<Record> rows;
        private long lastTick = -1;
        private int inspected, matches;
        private double bestDistance;
        private ConversationEndpoint best;
        private boolean finished;

        private ConversationQuery(ServerPlayer player, Villager carrier, UUID citizen, Map<String,Object> endpoint,
                Permission permission, ItemStack item, boolean admin, ConversationSelection selection,
                Function<String,UUID> ownerAddress) {
            caller = actor(player);
            this.carrier = carrier;
            this.citizen = citizen;
            this.permission = permission;
            this.item = item.copy();
            this.admin = admin;
            this.selection = selection;
            if (!"STORAGE".equals(endpoint.get("kind"))) throw new IllegalArgumentException("Choose a registered storage.");
            selector = StorageCodec.selector(object(endpoint.get("selector"))).body();
            var kind = (String) selector.get("kind");
            snapshot = store.snapshot();
            identities = adapter(player.level());
            identities.updateMetadata(snapshot);
            topologyRevision = identities.selectionRevision();
            expires = Math.addExact(player.level().getGameTime(), 40);
            var anchor = "ACTOR".equals(selector.get("anchor")) ? carrier.position() : player.position();
            anchorX = anchor.x;
            anchorY = anchor.y;
            anchorZ = anchor.z;
            if (kind.equals("SELECTED")) {
                if (selection == null || !selection.matches(caller, selector.get("selection_id")))
                    throw new SecurityException("Storage selection unavailable");
                rows = one(selection.storage);
            } else if (kind.equals("OWNER_ROLE") || kind.equals("DEFAULT")) {
                var owner = dev.aivillages.core.kernel.logistics.RecipientResolver.Selector.from(object(selector.get("owner")));
                UUID beneficiary = switch (owner.kind()) {
                    case ADDRESSED -> citizen;
                    case NAMED -> ownerAddress.apply(owner.label());
                    case EXPLICIT_ID -> ownerAddress.apply(owner.citizen().toString());
                };
                var role = kind.equals("DEFAULT") ? Role.DEFAULT : Role.valueOf((String)selector.get("role"));
                var assignment = snapshot.assignments().get(new RoleKey(new Owner(OwnerKind.CITIZEN, beneficiary), role));
                if (assignment == null || !snapshot.records().containsKey(assignment.storage())
                        || snapshot.records().get(assignment.storage()).generation() != assignment.storageGeneration())
                    throw new IllegalArgumentException("Select an assigned storage for this role.");
                rows = one(assignment.storage());
            } else {
                rows = snapshot.records().values().iterator();
            }
        }

        private Iterator<Record> one(UUID id) {
            var record = id == null ? null : snapshot.records().get(id);
            return (record == null ? List.<Record>of() : List.of(record)).iterator();
        }

        /** Per-tick D inspection limit. Label matches are considered only after scoped native eligibility. */
        public ConversationEndpoint step() {
            if (finished) return best;
            long now = caller.player().level().getGameTime();
            if (now == lastTick) return null;
            lastTick = now;
            if (now >= expires || !current(caller) || snapshot != store.snapshot()
                    || identities.selectionRevision() != topologyRevision || carrier.level() != caller.player().level())
                throw new IllegalStateException("Storage observation changed. Try again.");
            if ("SELECTED".equals(selector.get("kind")) && !selection.matches(caller, selector.get("selection_id")))
                throw new IllegalStateException("Storage selection changed. Select again.");
            for (int i = 0; i < StorageResolver.PER_TICK && rows.hasNext(); i++) {
                if (inspected++ >= StorageResolver.MAX_INSPECTED) throw new IllegalStateException("Storage observation incomplete.");
                var row = rows.next();
                if (!candidate(row)) continue;
                var binding = conversationBinding(caller.player(), carrier, citizen, row, permission, item, admin);
                if (binding == null || !withinBounds(binding)) continue;
                if (++matches > StorageResolver.MAX_CANDIDATES || matches > 1 && !"NEAREST_PUBLIC".equals(selector.get("kind")))
                    throw new IllegalArgumentException("Choose one authorized storage.");
                var member = binding.topology().members().getFirst();
                double dx = member.x() + .5 - anchorX;
                double dy = member.y() + .5 - anchorY;
                double dz = member.z() + .5 - anchorZ;
                double distance = dx * dx + dy * dy + dz * dz;
                var resolved = new ConversationEndpoint(row, binding);
                if (best == null || distance < bestDistance || distance == bestDistance && compare(resolved, best) < 0) {
                    best = resolved;
                    bestDistance = distance;
                }
            }
            if (rows.hasNext()) return null;
            if (best == null) throw new SecurityException("Authorized storage unavailable.");
            requireCurrent(caller.player(), carrier, citizen, best, permission, item, admin);
            finished = true;
            return best;
        }

        private boolean withinBounds(Binding binding) {
            return binding.topology().members().stream().allMatch(m -> {
                double dx = m.x() + .5 - anchorX;
                double dz = m.z() + .5 - anchorZ;
                return Math.abs(m.y() + .5 - anchorY) <= 4 && dx * dx + dz * dz <= 256;
            });
        }

        private boolean candidate(Record row) {
            if (row.state() != StorageRegistry.State.ACTIVE
                    || switch ((String) selector.get("container_type")) {
                        case "CHEST" -> row.adapterId().equals(StorageBindingRules.BARREL);
                        case "BARREL" -> !row.adapterId().equals(StorageBindingRules.BARREL);
                        default -> false;
                    }) return false;
            if ("NAMED".equals(selector.get("kind")))
                return StorageResolution.labelKey(row.label()).equals(StorageResolution.labelKey((String) selector.get("label")));
            return !"NEAREST_PUBLIC".equals(selector.get("kind")) || row.acl().stream().anyMatch(
                    g -> g.subject().kind() == OwnerKind.PUBLIC && g.permissions().contains(permission));
        }
    }

    private static int compare(ConversationEndpoint a, ConversationEndpoint b) {
        var x = a.binding().topology().members().getFirst();
        var y = b.binding().topology().members().getFirst();
        int order = Integer.compare(x.x(), y.x());
        if (order == 0) order = Integer.compare(x.y(), y.y());
        if (order == 0) order = Integer.compare(x.z(), y.z());
        return order == 0 ? a.storage().toString().compareTo(b.storage().toString()) : order;
    }

    @SuppressWarnings("unchecked")
    private static Map<String,Object> object(Object value) { return (Map<String,Object>) value; }

    public ConversationQuery conversationQuery(ServerPlayer player, Villager carrier, UUID citizen, Map<String,Object> endpoint,
            Permission permission, ItemStack item, boolean admin, ConversationSelection selection, Function<String,UUID> ownerAddress) {
        return new ConversationQuery(player, carrier, citizen, endpoint, permission, item, admin, selection, ownerAddress);
    }

    private Binding conversationBinding(ServerPlayer player, Villager carrier, UUID citizen, Record row,
                                          Permission operation, ItemStack item, boolean admin) {
        try {
            var access = logistics(player, carrier, citizen, Set.of(row.id()));
            if (admin) {
                return controls.test(access.caller.scope(), row.owner()) && live(access.caller, row)
                        ? access.savedEndpoint(row.id(), row.generation()) : null;
            }
            var check = access.current(() -> access.adapter().check(access.scope(), row.id(), operation, item));
            return check.eligible() ? check.binding() : null;
        } catch (IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
            return null;
        }
    }

    public void requireCurrent(ServerPlayer player, Villager carrier, UUID citizen, ConversationEndpoint target,
                               Permission permission, ItemStack item, boolean admin) {
        var row = store.snapshot().records().get(target.storage());
        var fresh = row == null ? null : conversationBinding(player, carrier, citizen, row, permission, item, admin);
        if (fresh == null || !StorageBindingRules.currentEndpoint(target.binding(), fresh) ||
                admin && !target.record().equals(row)) throw new SecurityException("Storage reference is out of date.");
    }

    public String publicAccess(ServerPlayer player, UUID storage, Set<Permission> permissions, Consumer<String> result) {
        var requested = Set.copyOf(permissions);
        if (!SHAREABLE.containsAll(requested)) throw new IllegalArgumentException("Public storage operation");
        return mutate(player, storage, Action.GRANT, null, result, (registry, caller, snapshot, row) -> {
            var grants = new ArrayList<>(row.acl().stream().filter(g -> g.subject().kind() != OwnerKind.PUBLIC).toList());
            if (!requested.isEmpty()) grants.add(new Grant(new Owner(OwnerKind.PUBLIC, null), requested));
            return registry.updateAcl(caller, snapshot.revision(), storage, row.revision(), grants);
        });
    }

    @FunctionalInterface
    private interface Mutation {
        CompletionStage<StorageMetadataStore.Ack> apply(StorageRegistry registry, Caller caller,
                                                        StorageRegistry.Snapshot snapshot, Record row);
    }

    private String mutate(ServerPlayer player, UUID storage, Action action, Owner beneficiary,
                          Consumer<String> result, Mutation mutation) {
        writable();
        var actor = actor(player);
        var snapshot = store.snapshot();
        var row = snapshot.records().get(storage);
        if (row == null || !controls.test(actor.scope(), row.owner()) || !live(actor, row)
                || beneficiary != null && !controls.test(actor.scope(), beneficiary)) {
            throw new SecurityException("Storage unavailable");
        }
        var registry = registry(actor, (requested, current) -> (requested == action || action == Action.GRANT && requested == Action.REVOKE)
                && row.equals(current) && live(actor, current));
        begin(() -> mutation.apply(registry, actor.caller(), snapshot, row).thenApply(ack ->
                ack.status() == ACKNOWLEDGED
                        ? "Storage " + action.name() + "=" + storage + " metadata_revision=" + ack.revision()
                        : "Storage " + action.name() + " refused: " + ack.status()), actor, result);
        return "Storage " + action.name() + " pending";
    }

    private RegistrationOffer offer(Actor actor, StorageRegistrationConfirmation.Draft draft, StorageSelection selection) {
        var offer = confirmations.offer(actor.scope(), draft, selection, selection.adapter(), tick());
        // Validates the internal representation with D's frozen codec. Only the public summary and ID leave the server.
        selection.witness(offer, epoch);
        return new RegistrationOffer(offer.id(), offer.summary());
    }

    private StorageSelection selectable(Actor actor, StorageRegistrationConfirmation.Draft draft) {
        writable();
        if (!current(actor) || !controls.test(actor.scope(), draft.owner()))
            throw new SecurityException("Storage owner control required");
        if (!draft.ownerLabel().equals(ownerName(actor, draft.owner())))
            throw new SecurityException("Storage owner changed. Select again.");
        if (draft.assignOwnerRole() && store.snapshot().assignments().containsKey(new RoleKey(draft.owner(), draft.role())))
            throw new IllegalStateException("Storage owner role already assigned");
        var nativeStorage = adapter(actor.player().level());
        var selection = StorageSelection.capture(actor.player(), nativeStorage);
        nativeStorage.updateMetadata(store.snapshot());
        if (!nativeStorage.unregistered(selection.entities(), null))
            throw new IllegalStateException("Storage is already registered or unverified");
        return selection;
    }

    private String ownerName(Actor actor, Owner owner) {
        return owner.kind() == OwnerKind.PLAYER ? actor.player().getName().getString() : ownerNames.apply(actor.scope(), owner);
    }

    private final class Registration {
        private final Actor actor;
        private final StorageRegistrationConfirmation.Offer<StorageSelection> offer;
        private final StorageIncarnationAdapter nativeStorage;
        private final StorageRegistry registry;
        private StorageIncarnationAdapter.Plan plan;
        private StorageSelection marked;
        private Binding written;
        private UUID storage;

        private Registration(Actor actor, StorageRegistrationConfirmation.Offer<StorageSelection> offer) {
            this.actor = actor;
            this.offer = offer;
            nativeStorage = adapter(offer.target().level());
            registry = registry(actor, this::permitted);
        }

        private boolean permitted(Action action, Record row) {
            if (!row.owner().equals(offer.draft().owner()) || !row.adapterId().equals(offer.adapter())
                    || !offer.draft().ownerLabel().equals(ownerName(actor, row.owner()))) return false;
            if (action == Action.REGISTER || action == Action.BIND) return exact(offer.target(), true, row.id());
            return action == Action.COMMIT_BIND && marked != null && written != null
                    && row.id().equals(written.storage()) && exact(marked, false, row.id())
                    && nativeCall(actor, row.id(), () -> nativeStorage.matchesPreparedWrite(written));
        }

        private boolean exact(StorageSelection expected, boolean unregistered, UUID pending) {
            if (!current(actor) || actor.player().level() != expected.level()) return false;
            var now = StorageSelection.capture(actor.player(), nativeStorage);
            return expected.matches(now) && (!unregistered || nativeStorage.unregistered(now.entities(), pending));
        }

        private CompletionStage<StorageMetadataStore.Ack> prepare(StorageMetadataStore.Ack ack) {
            if (ack.status() != ACKNOWLEDGED) return CompletableFuture.completedFuture(ack);
            storage = ack.storage();
            var snapshot = store.snapshot();
            nativeStorage.updateMetadata(snapshot);
            if (!registryAllowsBind(snapshot.records().get(storage)))
                throw new SecurityException("Storage selection changed before binding");
            var row = snapshot.records().get(storage);
            plan = nativeCall(actor, storage, () -> nativeStorage.plan(storage, row.generation(), offer.target().selected()));
            return registry.prepareBinding(actor.caller(), snapshot.revision(), storage, row.revision(), plan.intent().wire());
        }

        private boolean registryAllowsBind(Record row) {
            return !closed && controls.test(actor.scope(), row.owner()) && permitted(Action.BIND, row);
        }

        private CompletionStage<StorageMetadataStore.Ack> writeMarker(StorageMetadataStore.Ack ack) {
            if (ack.status() != ACKNOWLEDGED) return CompletableFuture.completedFuture(ack);
            var snapshot = store.snapshot();
            nativeStorage.updateMetadata(snapshot);
            var row = snapshot.records().get(storage);
            if (!registryAllowsBind(row)) throw new SecurityException("Storage selection changed before marker write");
            NativeCutPoints.reach(NativeCutPoints.Point.REGISTRATION_BEFORE_MARKER, storage, null, row.generation());
            written = nativeCall(actor, storage, () -> nativeStorage.write(plan));
            marked = StorageSelection.capture(actor.player(), nativeStorage);
            NativeCutPoints.reach(NativeCutPoints.Point.REGISTRATION_MARKER_WRITTEN, storage, null, row.generation());
            return registry.acknowledgeBinding(actor.caller(), snapshot.revision(), storage, row.revision(), written.wire(),
                    offer.draft().assignOwnerRole() ? offer.draft().role() : null);
        }

        private String report(StorageMetadataStore.Ack ack) {
            if (ack.status() != ACKNOWLEDGED)
                return "Storage registration " + (storage == null ? "refused" : "UNVERIFIED=" + storage) + ": " + ack.status();
            var row = store.snapshot().records().get(ack.storage());
            if (!live(actor, row)) return "Storage registration UNVERIFIED=" + storage;
            NativeCutPoints.reach(NativeCutPoints.Point.REGISTRATION_METADATA_ACKNOWLEDGED, storage, null, row.generation());
            return "Storage registered=" + storage + " adapter=" + row.adapterId()
                    + " revision=" + row.revision() + " generation=" + row.generation()
                    + " metadata_revision=" + ack.revision() + " state=VERIFIED_LIVE";
        }
    }

    private StorageRegistry registry(Actor actor, BiPredicate<Action, Record> permitted) {
        return new StorageRegistry(store, new StorageRegistry.Authority() {
            @Override public boolean controls(Caller caller, Owner target) {
                return authorized(actor, caller, () -> controls.test(actor.scope(), target));
            }
            @Override public boolean allows(Caller caller, Action action, Record row) {
                return authorized(actor, caller, () -> controls.test(actor.scope(), row.owner()) && permitted.test(action, row));
            }
            @Override public boolean mayGrant(Caller caller, Record row, Grant grant) {
                return SHAREABLE.containsAll(grant.permissions())
                        && authorized(actor, caller, () -> controls.test(actor.scope(), row.owner()) && permitted.test(Action.GRANT, row));
            }
        });
    }

    private boolean inspectPermission(Actor actor, Record row, StorageRegistry.Snapshot snapshot) {
        var context = actor.scope();
        var scope = new StorageAccessPolicy.Scope(context.scope().worldId(), context.scope().domainId(),
                context.principal().id(), null);
        var policy = new StorageAccessPolicy(store::snapshot, memberships,
                (ignored, owner) -> new StorageAccessPolicy.Control(scope, owner, snapshot.revision(), true,
                        controls.test(context, owner), SHAREABLE),
                (ignored, target, operation, tick) -> new StorageAccessPolicy.Protection(scope, target.id(), operation,
                        snapshot.revision(), tick, target.generation(),
                        row.equals(target) && live(actor, target) ? StorageAccessPolicy.Result.ALLOW : StorageAccessPolicy.Result.DENY),
                this::tick);
        return new StorageVisibility(store::snapshot, policy).lookup(scope, row.id(), Permission.INSPECT)
                instanceof StorageVisibility.Visible;
    }

    private boolean live(Actor actor, Record row) {
        if (store.readOnly() || !current(actor) || row.state() != StorageRegistry.State.ACTIVE) return false;
        var snapshot = store.snapshot();
        var raw = snapshot.bindings().get(row.id());
        if (!row.equals(snapshot.records().get(row.id())) || raw == null) return false;
        var binding = Binding.from(raw);
        var level = actor.player().level();
        if (!binding.topology().dimension().equals(level.dimension().identifier().toString())) return false;
        var adapter = adapter(level);
        adapter.updateMetadata(snapshot);
        return nativeCall(actor, row.id(), () -> adapter.resolve(row.id()).isPresent()) && snapshot == store.snapshot();
    }

    private StorageIncarnationAdapter adapter(ServerLevel level) {
        return adapters.computeIfAbsent(level, key -> new StorageIncarnationAdapter(key, store.snapshot().world(),
                (action, world, storage, pos) -> nativeAccess != null && world.equals(store.snapshot().world())
                        && nativeAccess.storage().contains(storage) && StorageSelection.permits(nativeAccess.player(), key, pos)));
    }

    private <T> T nativeCall(Actor actor, UUID storage, Supplier<T> action) {
        return nativeCall(actor, Set.of(storage), action);
    }
    private <T> T nativeCall(Actor actor, Set<UUID> storage, Supplier<T> action) {
        if (nativeAccess != null || !server.isSameThread() || !current(actor))
            throw new SecurityException("No current native storage authority");
        nativeAccess = new NativeAccess(actor.player(), storage);
        try { return action.get(); }
        finally { nativeAccess = null; }
    }

    /** Server-side read and transfer port limited to the original Job's explicit endpoints. */
    public final class LogisticsAccess {
        private final Actor caller;
        private final net.minecraft.world.entity.npc.villager.Villager carrier;
        private final StorageAccessPolicy.Scope scope;
        private final Set<UUID> selected;
        private final MinecraftStorageAdapter nativeStorage;
        private final StorageAccessPolicy policy;

        private LogisticsAccess(Actor caller, net.minecraft.world.entity.npc.villager.Villager carrier,
                UUID citizen, Set<UUID> selected) {
            this.caller = caller;
            this.carrier = carrier;
            this.selected = Set.copyOf(selected);
            if (selected.size() > 2) throw new IllegalArgumentException("Two explicit storage endpoints maximum");
            var context = caller.scope();
            var level = caller.player().level();
            scope = new StorageAccessPolicy.Scope(context.scope().worldId(), context.scope().domainId(),
                    context.principal().id(), citizen);
            var identities = StorageRegistration.this.adapter(level);
            policy = new StorageAccessPolicy(store::snapshot, memberships,
                    (requested, owner) -> new StorageAccessPolicy.Control(scope, owner, store.snapshot().revision(),
                            true, scope.equals(requested) && controls.test(context, owner), SHAREABLE),
                    (requested, target, operation, tick) -> {
                        var snapshot = store.snapshot();
                        boolean eligible = scope.equals(requested) && this.selected.contains(target.id())
                                && StorageRegistration.this.current(caller) && !store.readOnly()
                                && snapshot.records().get(target.id()) == target
                                && identities.resolve(target.id()).filter(binding -> binding.generation() == target.generation()
                                    && binding.topology().members().stream().allMatch(member ->
                                        permitted(level, new net.minecraft.core.BlockPos(member.x(), member.y(), member.z())))).isPresent();
                        return new StorageAccessPolicy.Protection(scope, target.id(), operation, snapshot.revision(),
                                tick, target.generation(), eligible ? StorageAccessPolicy.Result.ALLOW : StorageAccessPolicy.Result.DENY);
                    }, level::getGameTime);
            nativeStorage = new MinecraftStorageAdapter(level, identities, store::snapshot, policy,
                    (requested, storage, operation, member) -> scope.equals(requested) && this.selected.contains(storage)
                            && permitted(level, member));
        }

        private boolean permitted(ServerLevel level, net.minecraft.core.BlockPos pos) {
            return carrier.isAlive() && !carrier.isRemoved() && carrier.level() == level
                    && StorageSelection.permits(caller.player(), level, pos) && level.mayInteract(carrier, pos);
        }
        public StorageAccessPolicy.Scope scope() { return scope; }
        public MinecraftStorageAdapter adapter() { return nativeStorage; }
        public <T> T current(Supplier<T> action) {
            if (store.readOnly()) throw new SecurityException("Storage unavailable");
            StorageRegistration.this.adapter(caller.player().level()).updateMetadata(store.snapshot());
            return nativeCall(caller, selected, action);
        }
        /** Native incarnation only, for accounting a prior effect in the original owner scope. */
        public Binding savedEndpoint(UUID storage, long generation) {
            if (!selected.contains(storage)) throw new SecurityException("Original storage required");
            return current(() -> StorageRegistration.this.adapter(caller.player().level()).resolve(storage)
                    .filter(binding -> binding.generation() == generation).orElse(null));
        }
    }

    public LogisticsAccess logistics(ServerPlayer player, net.minecraft.world.entity.npc.villager.Villager carrier,
            UUID citizen, Set<UUID> selected) {
        var actor = actor(player);
        if (carrier.level() != player.level() || !controls.test(actor.scope(), new Owner(OwnerKind.CITIZEN, citizen)))
            throw new SecurityException("Current controlled carrier required");
        return new LogisticsAccess(actor, carrier, citizen, selected);
    }

    public record AssistanceSource(Source identity, int capacity, String inventoryRevision) {}

    /** Resolves only the original Job coordinate before checking current effect rights. */
    public AssistanceSource assistance(ServerPlayer player, Villager carrier, UUID citizen, ContainerRef original, Source expected) {
        var identities = adapter(player.level());
        identities.updateMetadata(store.snapshot());
        var selected = expected == null ? identities.registeredAt(new BlockPos(original.x(),original.y(),original.z())) : expected.storage();
        if (selected == null) return null;
        var access = logistics(player,carrier,citizen,Set.of(selected));
        return access.current(() -> {
            var identity = assistanceIdentity(identities,original,selected);
            if (identity == null || expected != null && !expected.equals(identity) || !withdrawal(access,selected)) return null;
            var observation = access.adapter().depositSpace(access.scope(),selected);
            return observation == null ? null : new AssistanceSource(identity,observation.emptyCapacity(),observation.inventoryRevision());
        });
    }

    public boolean permitsAssistedWithdrawal(ServerPlayer player, Villager carrier, UUID citizen, ContainerRef original, Source expected) {
        var access = logistics(player,carrier,citizen,Set.of(expected.storage()));
        return access.current(() -> expected.equals(assistanceIdentity(adapter(player.level()),original,expected.storage()))
                && withdrawal(access,expected.storage()));
    }

    private static boolean withdrawal(LogisticsAccess access, UUID storage) {
        return access.policy.evaluate(access.scope(),storage,Permission.WITHDRAW)
                .authorizesEffect(access.scope(),storage,Permission.WITHDRAW);
    }

    private static Source assistanceIdentity(StorageIncarnationAdapter identities, ContainerRef original, UUID storage) {
        var binding = identities.resolve(storage).orElse(null);
        if (binding == null || binding.topology().members().size() != 1
                || !binding.topology().dimension().equals(original.dimension())) return null;
        var member = binding.topology().members().getFirst();
        return member.x() == original.x() && member.y() == original.y() && member.z() == original.z()
                ? new Source(storage,binding.generation(),binding.topology().digest()) : null;
    }

    private Actor actor(ServerPlayer player) {
        var scope = contexts.apply(player);
        var actor = new Actor(player, scope, new Caller(scope.scope().worldId(), scope.principal().id()));
        if (!current(actor)) throw new SecurityException("Authenticated storage player required");
        return actor;
    }

    private boolean current(Actor actor) {
        var player = actor.player();
        return !closed && server.isSameThread() && player.isAlive() && !player.isRemoved() && !player.hasDisconnected()
                && !player.isSpectator() && actor.caller().world().equals(store.snapshot().world())
                && actor.scope().equals(contexts.apply(player)) && actor.caller().principal().equals(player.getUUID());
    }

    private boolean authorized(Actor actor, Caller caller, BooleanSupplier check) {
        if (closed || !actor.caller().equals(caller)) return false;
        var answer = new CompletableFuture<Boolean>();
        // The bounded D IO owner asks the server to revalidate. The server does not wait for this worker.
        server.execute(() -> {
            if (answer.isDone()) return;
            try { answer.complete(current(actor) && !store.readOnly() && check.getAsBoolean()); }
            catch (RuntimeException refused) { answer.complete(false); }
        });
        try { return answer.get(AUTHORITY_WAIT_MS, TimeUnit.MILLISECONDS); }
        catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); return false; }
        catch (ExecutionException | TimeoutException refused) { return false; }
        finally { answer.cancel(false); }
    }

    private void begin(Supplier<CompletionStage<String>> operation, Actor actor, Consumer<String> result) {
        if (writing) throw new IllegalStateException("Storage metadata writer is busy");
        writing = true;
        try {
            operation.get().whenCompleteAsync((message, error) -> {
                writing = false;
                if (current(actor)) result.accept(error == null ? message : "Storage operation unverified. Inspect before retrying.");
            }, server);
        } catch (RuntimeException refused) {
            writing = false;
            throw refused;
        }
    }

    private long tick() { return server.overworld().getGameTime(); }

    private void writable() {
        if (store.readOnly()) throw new IllegalStateException("Storage metadata is read-only: " + store.reason());
    }

    @Override public void close() {
        closed = true;
        confirmations.clear();
        adapters.values().forEach(StorageIncarnationAdapter::close);
        adapters.clear();
    }
}
