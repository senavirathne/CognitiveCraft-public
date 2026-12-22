package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Contracts.ActorRef;
import dev.aivillages.core.kernel.Contracts.ArtifactRef;
import dev.aivillages.core.kernel.Contracts.ContainerRef;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.LogisticsInvocation;
import dev.aivillages.core.kernel.LogisticsRuntimeAdapter;
import dev.aivillages.core.kernel.RequestCodec;
import dev.aivillages.core.kernel.ResourceDelivery.Stage;
import dev.aivillages.core.kernel.runtime.evidence.NativeDeposit;
import dev.aivillages.core.kernel.runtime.evidence.NativePickup;
import dev.aivillages.core.kernel.runtime.evidence.NativeRecipeJournal;
import dev.aivillages.fabric.runtime.evidence.EntityChunkRecord;
import dev.aivillages.fabric.runtime.evidence.EntityMembershipParticipant;
import dev.aivillages.fabric.runtime.evidence.NativeEntityStorage;
import dev.aivillages.fabric.storage.StorageRegistration;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.level.ChunkPos;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;

import static dev.aivillages.core.kernel.RecipeTransaction.fingerprint;

/** Readback of the original native inventory effects after the participants return from native storage. */
final class FabricLogisticsSavedEvidence {
    private record Witness(NativeRecipeJournal.Entry entry, NativeRecipeJournal.Participant participant) {}
    private record EntityRead(NativePickup.Trail trail, NativePickup.Chunk chunk, long revision,
                              CompletableFuture<EntityChunkRecord.Frame> frame) {}
    private record Readback(Jobs.Job original, List<EntityRead> entities) {}
    private final SettlementReadbacks<Readback> reads = new SettlementReadbacks<>();

    Jobs.Job nextReady() {
        var read = reads.poll();
        return read == null ? null : read.original();
    }

    String proof(Jobs.Job job, LogisticsInvocation invocation, List<NativeRecipeJournal.Entry> rows,
                 ArtifactRef method, ServerLevel level, StorageRegistration.LogisticsAccess storage) {
        try {
            return prove(job, invocation, rows, method, level, storage);
        } catch (IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
            reads.remove(job.id());
            return null;
        }
    }

    private String prove(Jobs.Job job, LogisticsInvocation invocation, List<NativeRecipeJournal.Entry> rows,
                         ArtifactRef method, ServerLevel level, StorageRegistration.LogisticsAccess storage) {
        if (!LogisticsRuntimeAdapter.needsSavedSettlement(job) || rows.isEmpty() || rows.size() > 32) return null;
        var last = rows.getLast();
        if (last.result() == null || !job.current().terminal().completion().id().equals(
                LogisticsRuntimeAdapter.awaitingSaves(last.result().digest()))) return null;

        var carrier = FabricRecipeParticipants.actorAddress(job.responsible());
        var withdrawal = addresses(carrier, invocation.source(), level, storage);
        var delivery = invocation.recipient() == null ? addresses(carrier, invocation.destination(), level, storage)
                : List.of(carrier, FabricRecipeParticipants.actorAddress(invocation.recipient()));
        if (withdrawal.isEmpty() || delivery.size() < 2) return null;

        var choice = fingerprint(RequestCodec.encode(job.request().request()));
        var evidence = replay(job, rows, method, choice, invocation.source() != null, withdrawal, delivery);
        if (evidence == null) return null;
        var participants = new FabricRecipeParticipants(new FabricGatewayWorld(level));
        for (var witness : evidence.values()) {
            if (!participants.restoredLogistics(witness.entry(), witness.participant())) return null;
        }
        List<NativePickup.Trail> trails = new ArrayList<>();
        for (ActorRef actor : invocation.recipient() == null ? List.of(job.responsible())
                                                           : List.of(job.responsible(), invocation.recipient())) {
            var witness = evidence.get(FabricRecipeParticipants.actorAddress(actor));
            if (!(level.getEntity(actor.entityId()) instanceof Villager entity) || witness == null) return null;
            var history = ((EntityMembershipParticipant) entity).cognitivecraft$membership();
            if (history == null || !history.complete()) return null;
            var trail = history.capture();
            if (!trail.entity().equals(actor.entityId()) || !trail.incarnation().equals(witness.participant().incarnation())
                    || trail.current().x() != entity.chunkPosition().x() || trail.current().z() != entity.chunkPosition().z()) return null;
            trails.add(trail);
        }
        if (!savedEntities(job, level, trails)) return null;
        reads.remove(job.id());
        return fingerprint(String.join("|", "native-logistics-saves/1", job.origin().scope().worldId().toString(),
                job.id().toString(), job.current().id().toString(), Long.toString(job.generation()), choice,
                String.join(",", rows.stream().map(row -> row.result().digest()).toList())));
    }

    // Reconstruct the last witnessed image of every participant from the original
    // attempt. Neither the notification nor a matching final quantity is proof.
    private static Map<String, Witness> replay(Jobs.Job job, List<NativeRecipeJournal.Entry> rows,
            ArtifactRef method, String choice, boolean hasSource, List<String> withdrawal, List<String> delivery) {
        var evidence = new LinkedHashMap<String, Witness>();
        if (hasSource ? rows.size() % 2 != 0 : rows.size() != 1) return null;
        for (int i = 0; i < rows.size(); i++) {
            var row = rows.get(i);
            var intent = row.intent();
            var result = row.result();
            var withdrawing = hasSource && i % 2 == 0;
            var use = withdrawing ? withdrawal : delivery;
            if (result == null || result.status() != NativeRecipeJournal.Status.APPLIED
                    || !LogisticsRuntimeAdapter.originalEffect(job, row) || !intent.method().equals(method.sha256())
                    || !intent.choice().equals(choice) || intent.batch() != (hasSource ? i / 2 : 0)
                    || intent.phase() != (withdrawing ? Stage.WITHDRAW : Stage.DEPOSIT)
                    || !intent.before().stream().map(NativeRecipeJournal.Participant::address).toList().equals(use)) return null;
            for (var before : intent.before()) {
                var previous = evidence.get(before.address());
                if (previous != null && !previous.participant().equals(before)) return null;
            }
            for (var after : result.after()) evidence.put(after.address(), new Witness(row, after));
        }
        return evidence;
    }

    private static List<String> addresses(String carrier, LogisticsInvocation.Endpoint endpoint, ServerLevel level,
                                          StorageRegistration.LogisticsAccess storage) {
        if (endpoint == null) return List.of(carrier);
        var binding = storage.savedEndpoint(endpoint.storage(), endpoint.generation());
        if (binding == null || !binding.topology().dimension().equals(level.dimension().identifier().toString())) return List.of();
        var list = new ArrayList<String>();
        list.add(carrier);
        for (var member : binding.topology().members()) {
            list.add(FabricRecipeParticipants.chestAddress(new ContainerRef(binding.topology().dimension(),
                    member.x(), member.y(), member.z())));
        }
        return List.copyOf(list);
    }

    private boolean savedEntities(Jobs.Job job, ServerLevel level, List<NativePickup.Trail> trails) {
        var port = NativeEntityStorage.get(level);
        if (port == null || !port.available()) return false;
        var readsForJob = reads.get(job.id());
        if (readsForJob == null || !readsForJob.original().equals(job)
                || !readsForJob.entities().stream().map(EntityRead::trail).distinct().toList().equals(trails)
                || readsForJob.entities().stream().anyMatch(row -> port.revision(pos(row.chunk())) != row.revision())) {
            List<EntityRead> scheduled = new ArrayList<>();
            reads.remove(job.id());
            for (var trail : trails) {
                for (var chunk : trail.chunks()) {
                    if (level.getChunkSource().getChunkNow(chunk.x(), chunk.z()) == null) return false;
                    var pos = pos(chunk);
                    scheduled.add(new EntityRead(trail, chunk, port.revision(pos), port.readFrame(pos)));
                }
            }
            reads.watch(job.id(), new Readback(job, List.copyOf(scheduled)),
                    scheduled.stream().map(EntityRead::frame).toArray(CompletableFuture<?>[]::new));
            return false;
        }
        for (var row : readsForJob.entities()) {
            if (level.getChunkSource().getChunkNow(row.chunk().x(), row.chunk().z()) == null) return false;
            if (!row.frame().isDone() || row.frame().isCompletedExceptionally()) return false;
            var frame = row.frame().getNow(null);
            if (frame == null || !frame.exists() || !frame.supported()
                    || frame.members().contains(row.trail().entity()) != row.trail().current().equals(row.chunk())) return false;
        }
        return true;
    }

    private static ChunkPos pos(NativePickup.Chunk ref) { return new ChunkPos(ref.x(), ref.z()); }

    static void begin(Villager actor, NativeRecipeJournal.Participant participant) {
        ((EntityMembershipParticipant) actor).cognitivecraft$beginMembership(participant.incarnation());
    }

    static void record(Villager actor, NativeRecipeJournal.Participant participant, NativeDeposit.Marker marker) {
        ((EntityMembershipParticipant) actor).cognitivecraft$membershipData().result(marker, participant.revision(), false);
    }
}
