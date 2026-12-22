package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Budgets;
import dev.aivillages.core.kernel.CitizenRegistry;
import dev.aivillages.core.kernel.JobLifecycleStore;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.LogisticsInvocation;
import dev.aivillages.core.kernel.LogisticsRuntimeAdapter;
import dev.aivillages.core.kernel.RequestCodec;
import dev.aivillages.core.kernel.ResourceLeaseService;
import dev.aivillages.core.kernel.ResourceLeases;
import dev.aivillages.core.kernel.WorkerDispatcher;
import dev.aivillages.core.kernel.logistics.DeliveryPolicy;
import dev.aivillages.core.kernel.logistics.FollowState;
import dev.aivillages.core.kernel.logistics.MobilityObservation;
import dev.aivillages.core.kernel.logistics.MobilityPolicy;
import dev.aivillages.core.kernel.logistics.RecipientDeliveryPolicy;
import dev.aivillages.core.kernel.logistics.RecipientResolver;
import dev.aivillages.core.kernel.logistics.TransferObservation;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit;
import dev.aivillages.core.kernel.runtime.evidence.NativeRecipeJournal;
import dev.aivillages.core.kernel.storage.StorageAccessPolicy;
import dev.aivillages.core.kernel.storage.StorageBindingRules;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.fabric.logistics.FollowObservationAdapter;
import dev.aivillages.fabric.logistics.MinecraftNavigationAdapter;
import dev.aivillages.fabric.logistics.MinecraftTransferAdapter;
import dev.aivillages.fabric.logistics.VillagerTransferAdapter;
import dev.aivillages.fabric.storage.StorageRegistration;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.time.Clock;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.ItemStack;
import static dev.aivillages.core.kernel.Budgets.Kind;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.*;
import static dev.aivillages.core.kernel.RecipeTransaction.fingerprint;
import static dev.aivillages.core.kernel.ResourceDelivery.Stage;
import static dev.aivillages.core.kernel.LogisticsInvocation.Mode;

/** A's native logistics execution port. D observes and applies one allowed operation at a time. */
final class FabricLogisticsRuntime implements WorkerDispatcher.NativeLogistics {
    private static final int MAX_LIVE = 4;
    private final MinecraftServer server;
    private final JobLifecycleStore jobs;
    private final CitizenRegistry citizens;
    private final ResourceLeaseService leases;
    private final NativeRecipeJournal journal;
    private final Supplier<StorageRegistration> registration;
    private final Executor writer;
    private final Clock clock;
    private final boolean writeSavedSettlement = "true".equalsIgnoreCase(
            System.getenv().getOrDefault("COGNITIVECRAFT_LOGISTICS_SAVE_SETTLEMENT", "false"));
    private final FabricLogisticsSavedEvidence savedEvidence = new FabricLogisticsSavedEvidence();
    private final LogisticsRuntimeAdapter owner;
    private final Map<Mode, ArtifactRef> methods = LogisticsRuntimeAdapter.compileMethods();
    private final Map<UUID, Run> live = new LinkedHashMap<>();
    private final Set<UUID> unopened = new LinkedHashSet<>();
    private final Map<UUID, ServerPlayer> admittedPlayers = new LinkedHashMap<>();
    private final UUID epoch = UUID.randomUUID();
    private long lastTick = -1;
    private int settlementCursor;

    FabricLogisticsRuntime(MinecraftServer server, JobLifecycleStore jobs, CitizenRegistry citizens,
            ResourceLeaseService leases, NativeRecipeJournal journal, Supplier<StorageRegistration> registration,
            Executor writer, Clock clock) {
        this.server = server;
        this.jobs = jobs;
        this.citizens = citizens;
        this.leases = leases;
        this.journal = journal;
        this.registration = registration;
        this.writer = writer;
        this.clock = clock;
        owner = new LogisticsRuntimeAdapter(jobs, clock, this::savedSettlementEvidence);
    }

    Jobs.Change submit(ServerPlayer player, TrustedContext origin, UUID proposal, Mode mode,
            UUID citizen, int ticks, UUID source, UUID destination, UUID recipient, String item, int quantity) {
        if (!currentPlayer(player, origin)) throw new SecurityException("Authenticated logistics principal required");
        var existing = jobs.bySubmission(proposal, origin).orElse(null);
        if (existing != null) {
            var bound = LogisticsInvocation.of(existing.request().request());
            if (bound == null || !origin.equals(existing.origin()) || bound.mode() != mode || bound.maxTicks() != ticks
                    || !existing.responsible().citizenId().equals(citizen) || !Objects.equals(id(bound.source()), source)
                    || !Objects.equals(id(bound.destination()), destination) || !Objects.equals(bound.item(), item)
                    || !Objects.equals(bound.recipient() == null ? null : bound.recipient().citizenId(), recipient)
                    || ((IntValue)existing.request().request().arguments().get("amount")).value() != quantity)
                return new Jobs.Change(Jobs.Code.REJECTED, null, Reason.STALE_OBSERVATION, 0);
            return new Jobs.Change(Jobs.Code.DUPLICATE, existing, null, 0);
        }
        if (admittedPlayers.size() >= MAX_LIVE)
            return new Jobs.Change(Jobs.Code.REJECTED, null, Reason.STORAGE_LIMIT_REACHED, 0);
        var actor = controlledCitizen(citizen, origin);
        var sender = loaded(actor.actor(), actor.lifecycle().generation(), origin, player.level());
        if (sender == null) throw new SecurityException("Current controlled logistics actor required");
        var target = recipient == null ? null : controlledCitizen(recipient, origin);
        if (target != null && loaded(target.actor(), target.lifecycle().generation(), origin, player.level()) == null)
            throw new SecurityException("Current controlled handoff recipient required");
        LogisticsInvocation.Endpoint from = null, to = null;
        String key = null;
        if (!mode.movesOnly()) {
            if (pendingStorage(source, destination)) throw new IllegalStateException("Storage awaits original transfer settlement");
            if (journal.fenced()) throw new IllegalStateException("Native effect journal unavailable");
            var probe = item(item);
            var port = access(player, sender, citizen, source, destination);
            var descriptor = port.adapter().describeItem(probe);
            if (!descriptor.defaultComponents() || descriptor.containerItem()) throw new IllegalArgumentException("Unsupported item");
            key = descriptor.fingerprint();
            from = endpoint(port, source, Permission.WITHDRAW, probe);
            to = endpoint(port, destination, Permission.DEPOSIT, probe);
        }
        if (mode == Mode.COME && destination != null) {
            var port = access(player, sender, citizen, null, destination);
            to = endpoint(port, destination, Permission.INSPECT, new ItemStack(net.minecraft.world.item.Items.STONE));
        }
        var point = mode == Mode.COME && to == null ? new LogisticsInvocation.Target(Math.round(player.getX() * 1000),
                Math.round(player.getY() * 1000), Math.round(player.getZ() * 1000)) : null;
        var invocation = new LogisticsInvocation(mode, actor.lifecycle().generation(), ticks, point, from, to,
                target == null ? null : target.actor(), target == null ? 0 : target.lifecycle().generation(), item, key);
        var limits = new Budgets.Limits(Map.of(Kind.ELAPSED_TICKS, (long) ticks + 1, Kind.OBSERVATIONS, (long) ticks + 1,
                Kind.TRAVEL_BLOCKS, 64L, Kind.ATTEMPTED_EFFECTS, 144L, Kind.COMMITTED_EFFECTS, 144L),
                clock.millis() + Math.min(90_000, 15_000 + ticks * 65L));
        var change = owner.submit(proposal, invocation.request(actor.actor(), quantity), origin,
                new ObservationRef(UUID.randomUUID(), player.level().getGameTime(), actor.actor().dimension()), limits);
        if (change.accepted() && change.job() != null) admittedPlayers.put(change.job().id(), player);
        return change;
    }

    @Override public void step(long tick) {
        if (tick <= lastTick) return;
        lastTick = tick;
        var rows = jobs.snapshot().jobs();
        if (jobs.ready()) admittedPlayers.keySet().removeIf(id -> rows.stream().noneMatch(row -> row.id().equals(id)
                && (row.state() == Jobs.State.READY || row.state() == Jobs.State.ACTIVE)));
        if (jobs.ready()) unopened.removeIf(id -> rows.stream().noneMatch(row -> row.id().equals(id) && !row.state().terminal()));
        for (var run : List.copyOf(live.values())) run.step();
        if (jobs.ready() && !rows.isEmpty()) {
            // Keep one recovery slot per second for restart, reconnect and lost notifications.
            // On other ticks a completed batch can only request a recheck of its original job.
            Jobs.Job pending;
            if (tick % 20 == 0) {
                settlementCursor %= rows.size();
                pending = rows.get(settlementCursor++);
            } else {
                pending = savedEvidence.nextReady();
                if (pending != null && !rows.contains(pending)) pending = null;
            }
            if (pending != null && LogisticsRuntimeAdapter.needsSavedSettlement(pending)) {
                var change = owner.settleSaved(pending);
                if (change.accepted()) {
                    NativeCutPoints.reach(NativeCutPoints.Point.SETTLEMENT_ACKNOWLEDGED, pending.id(),
                            pending.current().id(), pending.generation());
                    GatewayControl.releaseByEntity(pending.responsible().entityId(), pending.current().id());
                    var recipient = LogisticsInvocation.of(pending.request().request()).recipient();
                    if (recipient != null) GatewayControl.releaseByEntity(recipient.entityId(), pending.current().id());
                }
            }
        }
        if (!jobs.ready() || live.size() >= MAX_LIVE) return;
        for (var job : jobs.snapshot().jobs()) {
            var invocation = LogisticsInvocation.of(job.request().request());
            if (invocation == null || live.containsKey(job.id())) continue;
            if (job.state() == Jobs.State.CANCELLING && unopened.contains(job.id())) {
                // Cancelled after this process assigned it and before a native run opened: no effect can exist.
                var closed = owner.closeUnopened(job);
                if (closed.accepted() || closed.reason() != Reason.STORAGE_UNAVAILABLE) unopened.remove(job.id());
                return;
            }
            if (job.state() == Jobs.State.READY) {
                var change = owner.assign(job);
                if (change.accepted()) unopened.add(job.id());
                if (!change.accepted() && change.reason() != Reason.STORAGE_UNAVAILABLE && change.reason() != Reason.STALE_OBSERVATION)
                    jobs.transition(job.id(), job.guard(), Jobs.State.FAILED, change.reason(), job.origin());
                return;
            }
            if (job.state() == Jobs.State.ACTIVE && job.current() != null) {
                try {
                    var run = new Run(owner.open(job), invocation);
                    unopened.remove(job.id());
                    live.put(job.id(), run);
                    run.step();
                } catch (IllegalStateException stopping) {
                    // Jobs may already have fenced this assignment.
                }
                return;
            }
        }
    }

    @Override public boolean owns(UUID job, UUID attempt, long generation) {
        var run = live.get(job);
        return run != null && run.attempt.equals(attempt) && run.job.generation() == generation;
    }

    @Override public void close() {
        for (var run : live.values()) run.stopNative();
        live.clear();
        unopened.clear();
        admittedPlayers.clear();
    }

    /** Shared A lease observer returns the exact original loaded registry member. */
    ResourceLeases.Observation leaseObservation(ResourceLeases.Resource resource, ResourceLeases.OwnerFacts facts) {
        if (facts == null || facts.run() == null) return null;
        var run = live.values().stream().filter(row -> row.attempt.equals(facts.run()) && row.job.origin().equals(facts.origin()))
                .findFirst().orElse(null);
        if (run == null) return null;
        var member = run.resources.get(resource);
        if (member != null && run.authorized()) {
            var check = run.storage.current(() -> run.storage.adapter().check(run.storage.scope(),
                    member.binding().storage(), member.operation(), run.probe));
            if (check.eligible() && StorageBindingRules.currentEndpoint(member.binding(), check.binding()))
                return new ResourceLeases.Observation(resource, ObservationStatus.PRESENT, 1, member.incarnation().toString(),
                        leases.currentTick(), 1, null);
        }
        return new ResourceLeases.Observation(resource, ObservationStatus.UNKNOWN, 0, "unavailable",
                leases.currentTick(), 1, Reason.AUTHORITY_DENIED);
    }

    String status(Jobs.Job job) {
        var invocation = LogisticsInvocation.of(job.request().request());
        if (invocation == null) throw new SecurityException("Logistics Job unavailable");
        var attempt = job.current();
        var entries = attempt == null ? List.<NativeRecipeJournal.Entry>of() : journal.entries(attempt.id());
        long acknowledged = entries.stream().filter(FabricLogisticsRuntime::applied).count();
        long outstanding = entries.stream().filter(FabricLogisticsRuntime::applied).filter(e -> e.intent().phase() == Stage.WITHDRAW).count()
                - entries.stream().filter(FabricLogisticsRuntime::applied).filter(e -> e.intent().phase() == Stage.DEPOSIT).count();
        var run = live.get(job.id());
        long effects = attempt == null ? 0 : attempt.effects();
        if (run != null) effects = Math.max(effects, run.permit.usage().snapshot().getOrDefault(Kind.COMMITTED_EFFECTS, 0L));
        return "Logistics job=" + job.id() + " mode=" + invocation.mode() + " state=" + job.state() + " owner="
                + job.origin().principal().id() + " attempt=" + (attempt == null ? "-" : attempt.id()) + " generation=" + job.generation()
                + " reason=" + job.reason() + " effects=" + effects + " acknowledged=" + acknowledged + " fulfilled=" + job.fulfilled()
                + " custody=" + (LogisticsRuntimeAdapter.needsSavedSettlement(job) ? "AWAITING_PARTICIPANT_SAVES"
                    : job.state() == Jobs.State.INTERRUPTED && !invocation.mode().movesOnly() && !entries.isEmpty()
                    ? "RECONCILIATION_REQUIRED" : outstanding > 0 ? "IN_FLIGHT" : "NONE")
                + " phase=" + (run == null ? "-" : run.phase())
                + " evidence=" + (attempt == null || attempt.terminal() == null || attempt.terminal().completion() == null
                    ? "-" : attempt.terminal().completion().id()) + " settled="
                + (LogisticsRuntimeAdapter.savedSettlement(job, attempt) ? attempt.credited() : 0);
    }

    private boolean pendingStorage(UUID a, UUID b) {
        if (a == null && b == null) return false;
        for (var job : jobs.snapshot().jobs()) {
            if (!LogisticsRuntimeAdapter.needsSavedSettlement(job)) continue;
            var pending = LogisticsInvocation.of(job.request().request());
            if (a != null && (a.equals(id(pending.source())) || a.equals(id(pending.destination())))
                    || b != null && (b.equals(id(pending.source())) || b.equals(id(pending.destination())))) return true;
        }
        return false;
    }

    private String savedSettlementEvidence(Jobs.Job job) {
        if (journal.fenced()) return null;
        var player = server.getPlayerList().getPlayer(job.origin().principal().id());
        if (!currentPlayer(player, job.origin())) return null;
        var level = player.level();
        if (!job.responsible().dimension().equals(level.dimension().identifier().toString())
                || !(level.getEntity(job.responsible().entityId()) instanceof Villager carrier)) return null;
        var invocation = LogisticsInvocation.of(job.request().request());
        try {
            var nativeStorage = access(player, carrier, job.responsible().citizenId(), id(invocation.source()), id(invocation.destination()));
            return savedEvidence.proof(job, invocation, journal.entries(job.current().id()), methods.get(invocation.mode()), level, nativeStorage);
        } catch (IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
            return null;
        }
    }

    private static boolean applied(NativeRecipeJournal.Entry e) {
        return e.result() != null && e.result().status() == NativeRecipeJournal.Status.APPLIED;
    }

    private CitizenRegistry.Citizen controlledCitizen(UUID citizen, TrustedContext origin) {
        try { return citizens.query(citizen, origin); }
        catch (SecurityException unavailable) { throw new SecurityException("Citizen unavailable in your scope"); }
    }

    private Villager loaded(ActorRef ref, long generation, TrustedContext origin, ServerLevel level) {
        try {
            var row = citizens.query(ref.citizenId(), origin);
            if (!ref.equals(row.actor()) || row.lifecycle().generation() != generation || !citizens.controls(ref, origin)
                    || !citizens.available(ref) || !ref.dimension().equals(level.dimension().identifier().toString())) return null;
            return level.getEntity(ref.entityId()) instanceof Villager villager && villager.isAlive()
                    && !villager.isRemoved() && !villager.isBaby() && level.hasChunkAt(villager.blockPosition())
                    && level.isPositionEntityTicking(villager.blockPosition()) ? villager : null;
        } catch (SecurityException hidden) { return null; }
    }

    private static boolean currentPlayer(ServerPlayer player, TrustedContext origin) {
        return player != null && player.getUUID().equals(origin.principal().id()) && player.isAlive()
                && !player.isRemoved() && !player.hasDisconnected() && !player.isSpectator();
    }

    private StorageRegistration.LogisticsAccess access(ServerPlayer player, Villager carrier, UUID citizen,
            UUID source, UUID destination) {
        var endpoints = new LinkedHashSet<UUID>();
        if (source != null) endpoints.add(source);
        if (destination != null && !endpoints.add(destination)) throw new IllegalArgumentException("Distinct endpoints required");
        return registration.get().logistics(player, carrier, citizen, endpoints);
    }

    private static ItemStack item(String id) {
        var stack = new ItemStack(BuiltInRegistries.ITEM.getValue(Identifier.parse(id)));
        if (stack.isEmpty()) throw new IllegalArgumentException("Explicit registered item required");
        return stack;
    }

    private static LogisticsInvocation.Endpoint endpoint(StorageRegistration.LogisticsAccess storage, UUID id,
            Permission permission, ItemStack probe) {
        if (id == null) return null;
        var check = storage.current(() -> storage.adapter().check(storage.scope(), id, permission, probe));
        if (!check.eligible()) throw new SecurityException("Registered storage unavailable");
        return new LogisticsInvocation.Endpoint(id, check.binding().generation());
    }

    private record NativeMember(StorageBindingRules.Binding binding, UUID incarnation, Permission operation) { }
    private enum Phase { SOURCE_ROUTE, DESTINATION_ROUTE, WITHDRAW, DEPOSIT }
    private enum Transfer { WITHDRAW, DEPOSIT, HANDOFF }
    private enum Boundary {
        BEFORE_MUTATION, BEFORE_RESULT_WRITE, RESULT_ACKNOWLEDGED;

        NativeCutPoints.Point point(Transfer transfer) {
            return NativeCutPoints.Point.valueOf(transfer.name() + "_" + name());
        }
    }
    private record Stopped(ExecutionStatus status, Reason reason, String evidence) { }

    private final class Run {
        final LogisticsRuntimeAdapter.AttemptOwner permit;
        final Jobs.Job job;
        final LogisticsInvocation invocation;
        final UUID attempt;
        final MobilityPolicy.Actor actor;
        final Map<ResourceLeases.Resource, NativeMember> resources = new LinkedHashMap<>();
        ServerPlayer player;
        ServerLevel level;
        Villager sender, recipient;
        long deadline, lastAccounted, billedDistance;
        boolean started, cargo, uncertain, mutating;
        double distance;
        MobilityPolicy.Point feet;
        MinecraftNavigationAdapter.Route route;
        FollowObservationAdapter.Route follow;
        StorageRegistration.LogisticsAccess storage;
        StorageBindingRules.Binding source, destination;
        ItemStack probe;
        RecipientResolver.Bound target;
        MinecraftTransferAdapter courier;
        DeliveryPolicy.Session delivery;
        MinecraftTransferAdapter.Batch batch;
        VillagerTransferAdapter handoff;
        RecipientDeliveryPolicy.Session handoffPolicy;
        VillagerTransferAdapter.Cargo held;
        Phase phase;
        int batchIndex;
        boolean alternateApproach;
        List<ResourceLeases.Ref> refs = List.of();
        NativeRecipeJournal.Intent prepared;
        CompletableFuture<NativeRecipeJournal.Entry> io;
        Stopped stopped;

        Run(LogisticsRuntimeAdapter.AttemptOwner permit, LogisticsInvocation invocation) {
            this.permit = permit;
            this.job = permit.original();
            this.invocation = invocation;
            attempt = job.current().id();
            var origin = job.origin();
            var ref = job.responsible();
            actor = new MobilityPolicy.Actor(origin.scope().worldId(), origin.principal().id(), ref.citizenId(),
                    ref.entityId(), invocation.actorGeneration(), invocation.actorGeneration(), ref.dimension());
        }

        String phase() { return invocation.mode().movesOnly() ? "MOVEMENT" : phase == null ? "BINDING" : phase.name(); }

        boolean carrierCurrent() {
            return permit.current() && sender != null && loaded(job.responsible(), invocation.actorGeneration(), job.origin(), level) == sender
                    && GatewayControl.holds(sender, attempt);
        }

        boolean authorized() {
            if (!carrierCurrent() || !currentPlayer(player, job.origin()) || player.level() != level) return false;
            return recipient == null || loaded(invocation.recipient(), invocation.recipientGeneration(), job.origin(), level) == recipient
                    && GatewayControl.holds(recipient, attempt)
                    && level.mayInteract(player, recipient.blockPosition()) && level.mayInteract(sender, recipient.blockPosition())
                    && level.getWorldBorder().isWithinBounds(recipient.blockPosition());
        }

        ServerPlayer authenticated(UUID principal) {
            var connected = server.getPlayerList().getPlayer(principal);
            var observed = connected == null ? admittedPlayers.get(job.id()) : connected;
            return currentPlayer(observed, job.origin()) && observed.getUUID().equals(principal) ? observed : null;
        }

        void start() {
            player = authenticated(actor.principal());
            if (player == null) throw new SecurityException("Authenticated logistics player required");
            level = player.level();
            sender = loaded(job.responsible(), invocation.actorGeneration(), job.origin(), level);
            recipient = invocation.recipient() == null ? null : loaded(invocation.recipient(),
                    invocation.recipientGeneration(), job.origin(), level);
            if (sender == null || invocation.recipient() != null && recipient == null || !GatewayControl.acquire(sender, attempt)
                    || recipient != null && !GatewayControl.acquire(recipient, attempt))
                throw new SecurityException("Logistics participant is unavailable");
            if (!authorized()) throw new SecurityException("Current logistics authority required");
            // The original assignment now exclusively controls both native actors. Clear navigation
            // left by vanilla before admission. The D route still fences any later unowned path.
            GatewayControl.stopInputs(sender, attempt);
            if (recipient != null) GatewayControl.stopInputs(recipient, attempt);
            deadline = Math.addExact(level.getGameTime(), invocation.maxTicks());
            lastAccounted = level.getGameTime() - 1;
            feet = currentFeet();
            switch (invocation.mode()) {
                case COME -> {
                    if (invocation.destination() == null) {
                        route = navigation().comeCaptured(actor, invocation.captured().point(actor.dimension()));
                    } else {
                        storage = access(player, sender, actor.citizen(), null, id(invocation.destination()));
                        probe = new ItemStack(net.minecraft.world.item.Items.STONE);
                        destination = bind(invocation.destination(), Permission.INSPECT);
                        route = storage.current(() -> navigation().registeredStorage(actor, storage.scope(), destination,
                                Permission.INSPECT, storage.adapter()));
                    }
                }
                case FOLLOW -> follow = new FollowObservationAdapter(level, sender, (requested, tick) ->
                        new FollowObservationAdapter.Control(actor, carrierCurrent(), false, deadline, remainingTravel()),
                        this::authenticated).start(permit.step(), actor, player);
                default -> startTransfer();
            }
            started = true;
        }

        void startTransfer() {
            if (journal.fenced()) throw new IllegalStateException("Native effect journal unavailable");
            probe = item(invocation.item());
            storage = access(player, sender, actor.citizen(), id(invocation.source()), id(invocation.destination()));
            var description = storage.adapter().describeItem(probe);
            if (!description.fingerprint().equals(invocation.fingerprint())) throw new SecurityException("Item identity changed");
            source = bind(invocation.source(), Permission.WITHDRAW);
            destination = bind(invocation.destination(), Permission.DEPOSIT);
            int amount = Math.toIntExact(((IntValue)job.request().request().arguments().get("amount")).value());
            if (source != null && !stockAvailable(amount)) { fail(Reason.RESOURCE_MISSING); return; }
            if (invocation.mode() == Mode.TRANSFER_EXISTING) {
                delivery = new DeliveryPolicy.Session(new DeliveryPolicy.Goal(job.id(), actor.citizen(), described(source),
                        described(destination), description, amount, true, false));
                if (delivery.phase() != DeliveryPolicy.Phase.READY) throw new IllegalArgumentException("Courier eligibility " + delivery.reason());
                courier = new MinecraftTransferAdapter(level, sender, actor, storage.scope(), storage.adapter(), (requested, ordered) -> {
                    boolean allowed = mutating && authorized();
                    return new MinecraftTransferAdapter.Control(actor, allowed, allowed, job.generation());
                });
            } else {
                target = recipient();
                var scope = storage.scope();
                handoffPolicy = new RecipientDeliveryPolicy.Session(new RecipientDeliveryPolicy.Goal(job.id(), actor,
                        RecipientDeliveryPolicy.Target.of(Objects.requireNonNull(target.fresh(scope))),
                        source == null ? RecipientDeliveryPolicy.Source.EXISTING_CARRIER : RecipientDeliveryPolicy.Source.STORAGE,
                        source == null ? actor.citizen() : null, source == null ? null : described(source), description, amount));
                if (handoffPolicy.phase() != RecipientDeliveryPolicy.Phase.READY)
                    throw new IllegalArgumentException("Handoff eligibility " + handoffPolicy.reason());
                handoff = new VillagerTransferAdapter(level, sender, actor, scope, storage.adapter(), (goal, ordered) -> {
                    boolean allowed = mutating && authorized();
                    return new VillagerTransferAdapter.Control(actor, allowed, allowed, allowed, source == null,
                            allowed, job.generation(), RecipientDeliveryPolicy.MAX_SEPARATION);
                });
            }
            nextRoute(source == null ? Phase.DESTINATION_ROUTE : Phase.SOURCE_ROUTE);
        }

        void step() {
            try {
                if (stopped != null) { finish(); return; }
                if (!started) start();
                if (stopped != null) return;
                if (io != null && !io.isDone()) {
                    if (!authorized()) stopNative();
                    return;
                }
                if (io != null && mutating) {
                    acknowledge();
                    if (stopped != null || io != null) return;
                }
                if (follow != null) player = authenticated(actor.principal());
                if (!(follow == null ? authorized() : carrierCurrent())) {
                    authorityStopped();
                    return;
                }
                account();
                if (invocation.mode().movesOnly()) movement();
                else if (phase == Phase.WITHDRAW || phase == Phase.DEPOSIT) effect();
                else if (stepRoute()) {
                    phase = phase == Phase.SOURCE_ROUTE ? Phase.WITHDRAW : Phase.DEPOSIT;
                    route = null;
                }
            } catch (Budgets.Exhausted exhausted) {
                fail(Reason.BUDGET_EXHAUSTED);
            } catch (RuntimeException failure) {
                if (Boolean.getBoolean("cognitivecraft.gametest.trace")) failure.printStackTrace();
                fail(failure instanceof SecurityException ? Reason.AUTHORITY_DENIED : Reason.ACTION_FAILED);
            }
        }

        void account() {
            var now = currentFeet();
            distance += feet.distance(now);
            feet = now;
            long measured = (long)Math.ceil(distance);
            long tick = level.getGameTime();
            permit.usage().debit(Map.of(Kind.ELAPSED_TICKS, tick - lastAccounted, Kind.OBSERVATIONS, 1L,
                    Kind.TRAVEL_BLOCKS, measured - billedDistance));
            lastAccounted = tick;
            billedDistance = measured;
        }

        MobilityPolicy.Point currentFeet() {
            return new MobilityPolicy.Point(actor.dimension(), sender.getX(), sender.getY(), sender.getZ());
        }

        double remainingTravel() { return permit.usage().remaining(Kind.TRAVEL_BLOCKS); }

        void movement() {
            if (follow == null) {
                if (stepRoute()) stop(ExecutionStatus.SUCCEEDED, null, "live-motion:" + permit.step());
                return;
            }
            var observed = follow.step(this::move);
            if (observed.action() == FollowState.Action.EXPIRED && observed.reason() == FollowState.Reason.DEADLINE
                    && observed.tick() == observed.deadline())
                stop(ExecutionStatus.SUCCEEDED, null, "live-follow:" + permit.step());
            else if (observed.terminal()) fail(observed.reason() == FollowState.Reason.TRAVEL_LIMIT
                    ? Reason.BUDGET_EXHAUSTED : Reason.TARGET_UNAVAILABLE, observed + " diagnostic=" + follow.diagnostic());
        }

        boolean stepRoute() {
            var endpoint = phase == Phase.SOURCE_ROUTE ? source : phase == Phase.DESTINATION_ROUTE ? destination : null;
            var permission = phase == Phase.SOURCE_ROUTE ? Permission.WITHDRAW : Permission.DEPOSIT;
            if (endpoint != null && nativeReach(endpoint, permission)) {
                route.cancel();
                return true;
            }
            var observed = storage == null ? route.step(this::move) : storage.current(() -> route.step(this::move));
            if (observed.status() == MobilityObservation.Status.BLOCKED) {
                var blocker = observed.blocker();
                if (endpoint != null && !alternateApproach && (blocker == MobilityObservation.Blocker.NO_PROGRESS
                        || blocker == MobilityObservation.Blocker.UNREACHABLE) && level.getGameTime() < deadline
                        && remainingTravel() >= 2) {
                    var previous = route.goal().endpoint();
                    alternateApproach = true;
                    route = storage.current(() -> navigation().registeredStorage(actor, storage.scope(), endpoint,
                            permission, storage.adapter(), previous));
                    return false;
                }
                fail(observed.blocker() == MobilityObservation.Blocker.DEADLINE ? Reason.ACTION_TIMEOUT : Reason.TARGET_UNAVAILABLE,
                        observed + " diagnostic=" + route.diagnostic());
            }
            return observed.status() == MobilityObservation.Status.ARRIVED;
        }

        boolean nativeReach(StorageBindingRules.Binding endpoint, Permission operation) {
            if (!sender.onGround() || level.getGameTime() >= deadline) return false;
            var world = new FabricGatewayWorld(level);
            boolean inReach = endpoint.topology().members().stream().anyMatch(member -> {
                var p = new BlockPos(member.x(), member.y(), member.z());
                return level.hasChunkAt(p) && sender.distanceToSqr(p.getX()+.5, p.getY()+.5, p.getZ()+.5) <= 9
                        && world.recipeReach(sender, p);
            });
            if (!inReach) return false;
            var check = storage.current(() -> storage.adapter().check(storage.scope(), endpoint.storage(), operation, probe));
            return check.eligible() && StorageBindingRules.currentEndpoint(endpoint,check.binding()) && authorized();
        }

        boolean move(BooleanSupplier nativeCall) {
            var effect = permit.begin(permit.operation(), this::authorized);
            if (effect == null) return false;
            boolean moved = false;
            try { moved = nativeCall.getAsBoolean(); return moved; }
            catch (RuntimeException ambiguous) { moved = true; uncertain = true; throw ambiguous; }
            finally { effect.settle(moved); }
        }

        MinecraftNavigationAdapter navigation() {
            return new MinecraftNavigationAdapter(level, sender, (requested, tick) ->
                    new MinecraftNavigationAdapter.Control(actor, authorized(), new MobilityPolicy.Limits(
                        (int)Math.max(1, deadline - tick), Math.max(.001, remainingTravel()), 1.5, 8, 10), deadline));
        }

        void nextRoute(Phase next) {
            phase = next;
            alternateApproach = false;
            route = storage.current(() -> {
                if (next == Phase.SOURCE_ROUTE)
                    return navigation().registeredStorage(actor, storage.scope(), source, Permission.WITHDRAW, storage.adapter());
                if (destination != null)
                    return navigation().registeredStorage(actor, storage.scope(), destination, Permission.DEPOSIT, storage.adapter());
                return navigation().recipient(actor, storage.scope(), target);
            });
        }

        StorageBindingRules.Binding bind(LogisticsInvocation.Endpoint endpoint, Permission operation) {
            if (endpoint == null) return null;
            var checked = storage.current(() -> storage.adapter().check(storage.scope(), endpoint.storage(), operation, probe));
            if (!checked.eligible() || checked.binding().generation() != endpoint.generation())
                throw new SecurityException("Registered storage changed");
            var binding = checked.binding();
            for (var member : binding.topology().members()) {
                var resource = ResourceLeases.Resource.recipeSource(actor.world(), position(binding, member));
                if (resources.putIfAbsent(resource, new NativeMember(binding, member.incarnation(), operation)) != null)
                    throw new SecurityException("Overlapping storage participants");
            }
            return binding;
        }

        RecipientResolver.Bound recipient() {
            var resolver = new RecipientResolver(new RecipientResolver.Port() {
                @Override public RecipientResolver.View view(StorageAccessPolicy.Scope scope, long tick) {
                    return new RecipientResolver.View(scope, epoch, invocation.recipientGeneration(), tick, List.of(), true);
                }
                @Override public RecipientResolver.Citizen lookup(StorageAccessPolicy.Scope scope, UUID id, long tick) {
                    var ref = invocation.recipient();
                    if (!scope.equals(storage.scope()) || !id.equals(ref.citizenId()) || !authorized()) return null;
                    var slots = recipient.getInventory().getItems().stream()
                            .map(stack -> stack.isEmpty() ? "empty" : stack.getCount() + ":" + storage.adapter().describeItem(stack).fingerprint()).toList();
                    return new RecipientResolver.Citizen(scope, epoch, id, ref.entityId(), invocation.recipientGeneration(),
                            invocation.recipientGeneration(), "Recipient", ref.dimension(), fingerprint(String.join("/", slots)),
                            tick, true, true, true, Set.of(Permission.DEPOSIT));
                }
            }, level::getGameTime);
            var resolution = resolver.begin(storage.scope(), new RecipientResolver.Selector(RecipientResolver.Kind.EXPLICIT_ID,
                    null, invocation.recipient().citizenId()), Permission.DEPOSIT, true).step();
            if (resolution.endpoint() == null) throw new SecurityException("Recipient unavailable");
            return resolution.endpoint();
        }

        boolean claim() {
            if (resources.isEmpty()) return true;
            if (!leases.ready()) return false;
            if (refs.isEmpty()) {
                var outcome = leases.acquire(new ResourceLeases.Owner(job.id(), job.generation()),
                        resources.keySet().stream().map(resource -> new ResourceLeases.Demand(resource, 1)).toList(), 80, job.origin());
                refs = outcome.leases();
                if (refs.isEmpty() && outcome.code() == ResourceLeases.Code.REJECTED) fail(outcome.reason());
                return false;
            }
            if (refs.stream().allMatch(ref -> leases.validate(ref, job.origin()).usable())) return true;
            fail(Reason.TARGET_UNAVAILABLE);
            return false;
        }

        void effect() {
            if (level.getGameTime() >= deadline) { fail(Reason.ACTION_TIMEOUT); return; }
            if (!claim()) return;
            if (prepared == null) { prepare(); return; }
            io.join();
            if (!authorized()) { authorityStopped(); return; }
            storage.current(() -> { mutate(); return null; });
        }

        boolean stockAvailable(int outstanding) {
            var observed = storage.current(() -> storage.adapter().check(storage.scope(), source.storage(), Permission.WITHDRAW, probe));
            if (!observed.eligible() || !StorageBindingRules.currentEndpoint(source, observed.binding()))
                throw new SecurityException("Registered source changed");
            return observed.matchingItems() >= Math.min(outstanding, probe.getMaxStackSize());
        }

        void prepare() {
            if (phase == Phase.WITHDRAW && !stockAvailable(delivery == null ? handoffPolicy.remaining() : delivery.remaining())) {
                fail(Reason.RESOURCE_MISSING);
                return;
            }
            var before = storage.current(() -> {
                guardStorage();
                return participants();
            });
            prepared = new NativeRecipeJournal.Intent(permit.token(), job.id(), permit.step(), attempt, job.generation(),
                    permit.operation(), methods.get(invocation.mode()).sha256(), fingerprint(RequestCodec.encode(job.request().request())),
                    batchIndex, phase == Phase.WITHDRAW ? Stage.WITHDRAW : Stage.DEPOSIT, deadline,
                    FabricRecipeParticipants.evidence(before));
            var intent = prepared;
            io = CompletableFuture.supplyAsync(() -> {
                try { return journal.prepare(intent); }
                catch (IOException failed) { throw new UncheckedIOException(failed); }
            }, writer);
        }

        void guardStorage() {
            if (pendingStorage(id(invocation.source()), id(invocation.destination())))
                throw new SecurityException("Storage awaits original transfer settlement");
            var checkedIds = new LinkedHashSet<UUID>();
            for (var member : resources.values()) {
                var binding = member.binding();
                if (!checkedIds.add(binding.storage())) continue;
                var check = storage.adapter().check(storage.scope(), binding.storage(), member.operation(), probe);
                if (!check.eligible() || !StorageBindingRules.currentEndpoint(binding, check.binding()))
                    throw new SecurityException("Storage endpoint changed");
            }
        }

        List<FabricRecipeParticipants.Capture> participants() {
            var where = phase == Phase.WITHDRAW ? source : destination;
            var containers = where == null ? List.<ContainerRef>of()
                    : where.topology().members().stream().map(member -> position(where, member)).toList();
            return new FabricRecipeParticipants(new FabricGatewayWorld(level)).logistics(job.responsible(),
                    phase == Phase.DEPOSIT && destination == null ? invocation.recipient() : null, containers);
        }

        void mutate() {
            cut(Boundary.BEFORE_MUTATION);
            guardStorage();
            var before = participants();
            var observedBefore = FabricRecipeParticipants.evidence(before);
            boolean same = observedBefore.equals(prepared.before());
            var reservation = same ? permit.begin(prepared.operation(), this::authorized) : null;
            var status = NativeRecipeJournal.Status.UNCERTAIN;
            List<NativeRecipeJournal.Participant> after = List.of();
            var intent = prepared;
            if (reservation != null) {
                mutating = true;
                String effect = fingerprint(intent.token().toString());
                boolean settled = false;
                try {
                    if (writeSavedSettlement) for (var p : before)
                        if (p.container() == null) FabricLogisticsSavedEvidence.begin(participant(p), p.evidence());
                    before.forEach(p -> p.mark(new NativeDeposit.Marker(effect, intent.digest(), NativeDeposit.MarkerPhase.MUTATING, "")));
                    var observation = transfer();
                    var captures = participants();
                    after = FabricRecipeParticipants.evidence(captures);
                    status = observation.status() == TransferObservation.Status.REFUSED && observedBefore.equals(after)
                            ? NativeRecipeJournal.Status.NO_EFFECT
                            : provesTransfer(before, captures, observation) ? NativeRecipeJournal.Status.APPLIED : NativeRecipeJournal.Status.UNCERTAIN;
                    reservation.settle(status != NativeRecipeJournal.Status.NO_EFFECT);
                    settled = true;
                    if (status == NativeRecipeJournal.Status.APPLIED) cargo = phase == Phase.WITHDRAW;
                    var marked = new NativeRecipeJournal.Result(intent.token(), intent.digest(), status, after, permit.usage().snapshot());
                    var marker = new NativeDeposit.Marker(effect, intent.digest(), NativeDeposit.MarkerPhase.RESULT, marked.digest());
                    for (var p : captures) {
                        p.mark(marker);
                        if (writeSavedSettlement && p.container() == null && status == NativeRecipeJournal.Status.APPLIED)
                            FabricLogisticsSavedEvidence.record(participant(p), p.evidence(), marker);
                    }
                } catch (RuntimeException fault) {
                    if (!settled) reservation.settle(true);
                    if (Boolean.getBoolean("cognitivecraft.gametest.trace")) fault.printStackTrace();
                    status = NativeRecipeJournal.Status.UNCERTAIN;
                    after = List.of();
                }
            } else if (same) {
                status = NativeRecipeJournal.Status.NO_EFFECT;
                after = observedBefore;
            }
            uncertain = status == NativeRecipeJournal.Status.UNCERTAIN;
            var result = new NativeRecipeJournal.Result(intent.token(), intent.digest(), status, after, permit.usage().snapshot());
            mutating = true;
            cut(Boundary.BEFORE_RESULT_WRITE);
            io = CompletableFuture.supplyAsync(() -> {
                try { return journal.result(result); }
                catch (IOException failed) { throw new UncheckedIOException(failed); }
            }, writer);
        }

        /** Reports the current transfer phase's boundary to the native cut observer. */
        void cut(Boundary boundary) {
            NativeCutPoints.reach(boundary.point(phase == Phase.WITHDRAW ? Transfer.WITHDRAW
                    : destination == null ? Transfer.HANDOFF : Transfer.DEPOSIT), job.id(), attempt, job.generation());
        }

        private Villager participant(FabricRecipeParticipants.Capture capture) {
            return capture.address().equals(FabricRecipeParticipants.actorAddress(job.responsible())) ? sender : recipient;
        }

        boolean provesTransfer(List<FabricRecipeParticipants.Capture> before, List<FabricRecipeParticipants.Capture> after,
                TransferObservation observation) {
            if (observation.status() != (phase == Phase.WITHDRAW ? TransferObservation.Status.LIVE_WITHDRAWN
                    : TransferObservation.Status.LIVE_DEPOSITED) || before.size() != after.size()) return false;
            var key = FabricConcreteRecipeChoices.itemKey(level, probe);
            int endpointDelta = 0;
            int expectedCarrier = phase == Phase.WITHDRAW ? observation.quantity() : -observation.quantity();
            for (int i = 0; i < before.size(); i++) {
                var a = before.get(i);
                var b = after.get(i);
                if (a.inventory() != b.inventory() || !a.evidence().incarnation().equals(b.evidence().incarnation())) return false;
                var changes = new HashMap<dev.aivillages.core.kernel.production.RecipeChoice.ItemKey, Integer>();
                a.slots().forEach(slot -> changes.merge(slot.item(), -slot.count(), Integer::sum));
                b.slots().forEach(slot -> changes.merge(slot.item(), slot.count(), Integer::sum));
                if (changes.entrySet().stream().anyMatch(entry -> !key.equals(entry.getKey()) && entry.getValue() != 0)) return false;
                int delta = changes.getOrDefault(key, 0);
                if (i == 0 && delta != expectedCarrier) return false;
                if (i > 0) {
                    if (expectedCarrier > 0 ? delta > 0 : delta < 0) return false;
                    endpointDelta += delta;
                }
            }
            return endpointDelta == -expectedCarrier;
        }

        TransferObservation transfer() {
            if (courier != null) {
                TransferObservation observation;
                if (phase == Phase.WITHDRAW) {
                    var withdrawal = courier.withdraw(delivery, source, destination, probe, null);
                    batch = withdrawal.batch();
                    observation = withdrawal.observation();
                } else observation = courier.deposit(batch);
                delivery.observe(observation);
                return observation;
            }
            if (phase == Phase.WITHDRAW) {
                var withdrawal = handoff.withdraw(handoffPolicy, source, target, probe);
                held = withdrawal.cargo();
                return withdrawal.observation();
            }
            if (source == null) {
                var existing = handoff.existing(handoffPolicy, target, probe, (goal, tick) -> selected(tick));
                held = existing.cargo();
                if (held == null) return existing.observation();
            }
            return handoff.handoff(held);
        }

        VillagerTransferAdapter.Selection selected(long tick) {
            int remaining = handoffPolicy.remaining();
            var slots = new ArrayList<VillagerTransferAdapter.SelectedSlot>();
            for (int i = 0; i < sender.getInventory().getContainerSize() && remaining > 0; i++) {
                var stack = sender.getInventory().getItem(i);
                if (!ItemStack.isSameItemSameComponents(stack, probe)) continue;
                int quantity = Math.min(remaining, stack.getCount());
                slots.add(new VillagerTransferAdapter.SelectedSlot(i, stack, quantity));
                remaining -= quantity;
            }
            return remaining == 0 ? new VillagerTransferAdapter.Selection(actor.principal(), job.id(), actor.citizen(), tick, slots) : null;
        }

        void acknowledge() {
            var result = io.join().result();
            cut(Boundary.RESULT_ACKNOWLEDGED);
            if (!release() || !jobs.ready()) return;
            var checkpoint = permit.checkpoint();
            if (!checkpoint.accepted()) { fail(checkpoint.reason()); return; }
            io = null;
            mutating = false;
            prepared = null;
            if (result.status() != NativeRecipeJournal.Status.APPLIED) {
                fail(result.status() == NativeRecipeJournal.Status.NO_EFFECT ? Reason.RESOURCE_MISSING : Reason.INTERRUPTED);
                return;
            }
            if (!authorized()) { authorityStopped(); return; }
            if (phase == Phase.WITHDRAW) {
                nextRoute(Phase.DESTINATION_ROUTE);
                return;
            }
            if (delivery != null ? delivery.remaining() == 0 : handoffPolicy.remaining() == 0) {
                stop(ExecutionStatus.SUCCEEDED, null, writeSavedSettlement
                        ? LogisticsRuntimeAdapter.awaitingSaves(result.digest()) : "journal-live:" + result.digest());
                return;
            }
            batchIndex++;
            nextRoute(Phase.SOURCE_ROUTE);
        }

        boolean release() {
            if (refs.isEmpty()) return true;
            if (!leases.ready()) return false;
            var result = leases.release(refs, job.origin());
            if (result.code() == ResourceLeases.Code.PENDING || result.code() == ResourceLeases.Code.RELEASED
                    || result.code() == ResourceLeases.Code.STALE || result.code() == ResourceLeases.Code.EXPIRED) {
                refs = List.of();
                return true;
            }
            return false;
        }

        void authorityStopped() {
            if (cargo || uncertain) { fail(Reason.INTERRUPTED); return; }
            var visible = jobs.query(job.id(), job.origin());
            if (visible.state() == Jobs.State.CANCELLING || visible.cancellationOutcome() != null) {
                stop(ExecutionStatus.CANCELLED, Reason.CANCELLED, null);
                return;
            }
            if (!jobs.ready()) { stopNative(); return; }
            fail(clock.millis() >= job.allowance().deadlineEpochMillis() ? Reason.BUDGET_EXHAUSTED : Reason.AUTHORITY_DENIED);
        }

        void fail(Reason reason) { fail(reason, null); }

        /** The job outcome keeps only its reason; the log keeps the native rule that decided it. */
        void fail(Reason reason, String detail) {
            if (cargo || uncertain || mutating) stop(ExecutionStatus.INTERRUPTED, Reason.INTERRUPTED, null);
            else stop(ExecutionStatus.FAILED, reason == null ? Reason.ACTION_FAILED : reason, null);
            AiVillages.LOG.info("Logistics job {} stopped {} {}{}", permit.step(), stopped.status(), stopped.reason(),
                    detail == null ? "" : ": " + detail);
        }

        void stop(ExecutionStatus status, Reason reason, String evidence) {
            stopped = new Stopped(status, reason, evidence);
            stopNative();
        }

        void stopNative() {
            if (sender == null || !GatewayControl.holds(sender, attempt)) return;
            if (route != null) route.cancel();
            if (follow != null) follow.cancel();
            if (sender.getNavigation().isDone()) GatewayControl.stopInputs(sender, attempt);
        }

        void finish() {
            if (io != null && !io.isDone() || !release() || !jobs.ready()) return;
            var change = permit.publish(stopped.status(), stopped.reason(), stopped.evidence());
            if (!change.accepted() && change.reason() == Reason.STORAGE_UNAVAILABLE) return;
            if (stopped.status() != ExecutionStatus.INTERRUPTED
                    && !(writeSavedSettlement && stopped.status() == ExecutionStatus.SUCCEEDED && !invocation.mode().movesOnly())) {
                GatewayControl.releaseByEntity(job.responsible().entityId(), attempt);
                if (invocation.recipient() != null) GatewayControl.releaseByEntity(invocation.recipient().entityId(), attempt);
            }
            live.remove(job.id());
            admittedPlayers.remove(job.id());
        }
    }

    private static UUID id(LogisticsInvocation.Endpoint endpoint) { return endpoint == null ? null : endpoint.storage(); }

    private static DeliveryPolicy.Endpoint described(StorageBindingRules.Binding endpoint) {
        return new DeliveryPolicy.Endpoint(endpoint.topology().world(), endpoint.storage(), endpoint.topology().dimension(),
                Set.copyOf(endpoint.topology().members().stream().map(StorageBindingRules.Member::incarnation).toList()));
    }

    private static ContainerRef position(StorageBindingRules.Binding binding, StorageBindingRules.Member member) {
        return new ContainerRef(binding.topology().dimension(), member.x(), member.y(), member.z());
    }
}
