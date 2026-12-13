"""Package A instrumentation into the isolated baseline observer, never the release."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import ROOT, SDK, java, digest

out = ROOT / 'build/parallel-a/classes'
out.mkdir(parents=True, exist_ok=True)
release = ROOT / 'fabric/build/libs/ai-villages-0.1.0.jar'
before = digest(release)
cp = [release, SDK / 'minecraft-client.jar', *sorted((SDK / 'libraries').rglob('*.jar')),
      *sorted((ROOT / 'build/server-sdk/libs').glob('*.jar'))]
sources = sorted((ROOT / 'e2e/parallel_a/java').rglob('*.java'))
# Preserve exact native mutation signatures for A05's component-hook review.
api = ROOT / 'build/parallel-a/source-audit/a05-ItemStack-api.txt'
api.parent.mkdir(parents=True, exist_ok=True)
api.write_text(subprocess.check_output([java('javap'), '-p', '-cp', os.pathsep.join(map(str,cp)),
    'net.minecraft.world.item.ItemStack'], text=True))
# Level.getBlockState can request a chunk and refresh its UNKNOWN ticket even
# after hasChunkAt succeeds. Keep A's unload observations off that loading path.
# Adapt the reviewed frozen observer under a distinct test-only class, without
# editing or shadowing B's shared source or touching the production release.
baseline_source = ROOT / 'e2e/observer/java/dev/aivillages/fabric/E2EObserver.java'
# EK extends the shared observer. Preserve the exact verified J06 input for A's
# independent, non-loading adaptation without replacing the current checkout.
baseline_revision = "HEAD"
if os.environ.get("GITHUB_REF", "").startswith("refs/heads/work/ek"):
    baseline_revision = subprocess.check_output(
        [sys.executable, ROOT / "e2e/ek/lineage.py"], cwd=ROOT, text=True).strip()
    assert baseline_revision == "033f8bc101c6d4d3e2ca9770a1ae60b26028e552"
    relative = baseline_source.relative_to(ROOT).as_posix()
    baseline_source = ROOT / "build/parallel-a/source-audit" / relative
    baseline_source.parent.mkdir(parents=True, exist_ok=True)
    baseline_source.write_bytes(subprocess.check_output(
        ["git", "show", baseline_revision + ":" + relative], cwd=ROOT))
baseline_sha = digest(baseline_source)
assert baseline_sha == 'e540767797ed94242f171c90beb1aa5c96a099f1e8f46ad3a22a8a5b6daf3d2c', baseline_sha
adapted = baseline_source.read_text()
replacements = {
    'public final class E2EObserver implements ModInitializer':
        'public final class RuntimeAArenaObserver implements ModInitializer',
    'if (!level.hasChunkAt(pos)) continue;':
        'var observedChunk = level.getChunkSource().getChunkNow(pos.getX() >> 4, pos.getZ() >> 4);\n'
        '            if (observedChunk == null) continue;',
    'level.getBlockState(pos)': 'observedChunk.getBlockState(pos)',
    'level.getBlockState(pos.offset(0,dy,0))': 'observedChunk.getBlockState(pos.offset(0,dy,0))',
    'level.getBlockState(pos.below())': 'observedChunk.getBlockState(pos.below())',
    'level.getBlockEntity(pos)': 'observedChunk.getBlockEntities().get(pos)',
}
for original, replacement in replacements.items():
    assert adapted.count(original) == 1, original
    adapted = adapted.replace(original, replacement)
log_original='''Files.writeString(root.resolve("server/observations.jsonl"), data + "\\n",
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);'''
log_replacement='''if ("true".equalsIgnoreCase(System.getenv("COGNITIVECRAFT_A04_PROBE")))
                RuntimeAObservationLog.append(root.resolve("server/observations.jsonl"), encoded);
            else RuntimeAObservationEpoch.append(root.resolve("server/observations.jsonl"), data);'''
assert adapted.count(log_original)==1
adapted=adapted.replace(log_original,log_replacement)
deferred={
    'private final AtomicReference<String> pending = new AtomicReference<>();':
        'private final AtomicReference<Object> pending = new AtomicReference<>();',
    'if (++ticks % snapshotTicks == 0) pending.set(JSON.toJson(snapshot(server)));':
        'if (++ticks % snapshotTicks == 0) {\n'
        '                var captured = snapshot(server);\n'
        '                boolean defer = "true".equalsIgnoreCase(System.getenv("COGNITIVECRAFT_A04_PROBE"))\n'
        '                        || "true".equalsIgnoreCase(System.getenv("COGNITIVECRAFT_A06_HARVEST_PROBE"))\n'
        '                        || System.getenv("COGNITIVECRAFT_A10_PROFILE") != null;\n'
        '                pending.set(defer ? captured : JSON.toJson(captured));\n'
        '            }',
    'var data = pending.getAndSet(null);\n        if (data == null) return;':
        'var captured = pending.getAndSet(null);\n        if (captured == null) return;\n'
        '        var encoded = captured instanceof JsonObject frame ? RuntimeAObservationJson.encodeCapture(frame) : null;\n'
        '        String data = encoded != null ? encoded.data() : (String)captured;',
}
for original,replacement in deferred.items():
    assert adapted.count(original)==1,original
    adapted=adapted.replace(original,replacement)
# Preserve every native authorization and query. Only the serialization of the
# resulting immutable Job record is memoized; dynamic dispatch fields stay fresh.
assert adapted.count('JSON.toJsonTree(job)')==2
adapted=adapted.replace('JSON.toJsonTree(job)','RuntimeAObservationJson.job(job)')
lease_encoding='JSON.toJsonTree(kernel.leaseOwner().snapshot().leases().stream()'
assert adapted.count(lease_encoding)==1
adapted=adapted.replace(lease_encoding,'RuntimeAObservationJson.leases(player.getUUID(),kernel.leaseOwner().snapshot().leases().stream()')
assert adapted.count('JSON.toJsonTree(view).getAsJsonObject()')==1
adapted=adapted.replace('JSON.toJsonTree(view).getAsJsonObject()','RuntimeAObservationJson.run(player.getUUID(),id,view)')
# Reuse only the completed JSON object for equal observations of immutable native block states.
block_rows = {
    'private final int[] observationArea = observationArea();':
        'private final int[] observationArea = observationArea();\n'
        '    private final RuntimeAObservationJson.BlockRows blockRows = new RuntimeAObservationJson.BlockRows();',
    'var blocks = new JsonObject(); var containers = new JsonObject();':
        'blockRows.begin(); var containers = new JsonObject();',
    'blocks.addProperty(key, observedChunk.getBlockState(pos).toString());':
        'blockRows.add(x, observationArea[1], z, observedChunk.getBlockState(pos));',
    'blocks.addProperty(x+","+(observationArea[1]+dy)+","+z,observedChunk.getBlockState(pos.offset(0,dy,0)).toString());':
        'blockRows.add(x, observationArea[1]+dy, z, observedChunk.getBlockState(pos.offset(0,dy,0)));',
    'blocks.addProperty(x + ",200," + z, observedChunk.getBlockState(pos.below()).toString());':
        'blockRows.add(x, 200, z, observedChunk.getBlockState(pos.below()));',
    'out.add("blocks", blocks);': 'out.add("blocks", blockRows.finish());',
}
for original, replacement in block_rows.items():
    assert adapted.count(original) == 1, original
    adapted = adapted.replace(original, replacement)
# One current native query covers the arena. Potentially occupied columns
# still use the original narrow query, including native multipart handling.
column_queries = {
    'var placementColumnsClear = new JsonObject();':
        'var placementColumnsClear = new JsonObject();\n'
        '        var placementOccupants = level.getEntities((net.minecraft.world.entity.Entity)null,\n'
        '                new AABB(observationArea[0], observationArea[1], observationArea[2],\n'
        '                        observationArea[3] + 1, observationArea[1] + 3, observationArea[4] + 1),\n'
        '                e -> e.isAlive() && !e.isSpectator());',
    'placementColumnsClear.addProperty(key, level.getEntities((net.minecraft.world.entity.Entity)null,\n'
    '                    column, e -> e.isAlive() && !e.isSpectator()).isEmpty());':
        'boolean overlaps = false;\n'
        '            for (var entity : placementOccupants) {\n'
        '                if (entity.getBoundingBox().intersects(column)) { overlaps = true; break; }\n'
        '            }\n'
        '            placementColumnsClear.addProperty(key, !overlaps || level.getEntities((net.minecraft.world.entity.Entity)null,\n'
        '                    column, e -> e.isAlive() && !e.isSpectator()).isEmpty());',
}
for original, replacement in column_queries.items():
    assert adapted.count(original) == 1, original
    adapted = adapted.replace(original, replacement)
# Cache immutable coordinates and query boxes, never native blocks/entities or
# their occupancy. Every original live query, level and capture remains.
geometry={
    'private final int assessmentMaxDy = assessmentMaxDy();':
        'private final int assessmentMaxDy = assessmentMaxDy();\n'
        '    private final RuntimeAObservationGeometry<BlockPos,AABB> observationGeometry =\n'
        '            new RuntimeAObservationGeometry<>(observationArea,assessment,assessmentMaxDy,BlockPos::new,AABB::new);',
    'for (int x = observationArea[0]; x <= observationArea[3]; x++)\n'
    '            for (int z = observationArea[2]; z <= observationArea[4]; z++) {':
        'for (var observedColumn : observationGeometry.columns()) {\n'
        '            int x=observedColumn.x(), z=observedColumn.z();',
    'var pos = new BlockPos(x, observationArea[1], z); String key = x + ","+observationArea[1]+"," + z;':
        'var pos = observedColumn.position(); String key = observedColumn.key();',
    'var column = new AABB(x, observationArea[1], z, x + 1, observationArea[1] + 3, z + 1);':
        'var column = observedColumn.bounds();',
    'pos.offset(0,dy,0)': 'observedColumn.assessmentPosition(dy)',
    'pos.below()': 'observedColumn.below()',
    'new AABB(observationArea[0], observationArea[1], observationArea[2],\n'
    '                        observationArea[3] + 1, observationArea[1] + 3, observationArea[4] + 1)':
        'observationGeometry.occupancyBounds()',
}
for original,replacement in geometry.items():
    assert adapted.count(original)==1,original
    adapted=adapted.replace(original,replacement)
actor_box='new AABB(observationArea[0]-2,observationArea[1]-2,observationArea[2]-2,\n                observationArea[3]+3,observationArea[1]+5,observationArea[4]+3)'
assert adapted.count(actor_box)==2
adapted=adapted.replace(actor_box,'observationGeometry.actorsBounds()')
assert 'level.getBlockState(' not in adapted and 'level.getBlockEntity(' not in adapted
generated = ROOT / 'build/parallel-a/generated/RuntimeAArenaObserver.java'
generated.parent.mkdir(parents=True, exist_ok=True)
generated.write_text(adapted)
sources.append(generated)
# A second bounded arena supplies a real independently loaded worker while the
# interrupted actor's arena is absent. Both observers use only existing chunks.
secondary = adapted.replace('RuntimeAArenaObserver', 'RuntimeASecondaryObserver')
assert secondary.count('private final int[] observationArea = observationArea();') == 1
secondary = secondary.replace('private final int[] observationArea = observationArea();',
    'private final int[] observationArea = new int[]{319,208,63,340,78};')
for name in ('snapshot.tmp', 'snapshot.json', 'observations.jsonl'):
    assert secondary.count('server/' + name) == (2 if name=='observations.jsonl' else 1)
    secondary = secondary.replace('server/' + name, 'server/secondary-' + name)
secondary_source = generated.with_name('RuntimeASecondaryObserver.java')
secondary_source.write_text(secondary)
sources.append(secondary_source)
subprocess.run([java('javac'), '--release', '25', '-proc:none', '-encoding', 'UTF-8',
                '-cp', os.pathsep.join(map(str, cp)), '-d', str(out), *map(str, sources)], check=True)
observer = ROOT / 'build/e2e-driver/observer.jar'
shutil.copy2(observer, observer.with_name('observer-baseline.jar'))
with ZipFile(observer.with_name('observer-baseline.jar')) as source, ZipFile(observer, 'w') as target:
    for entry in source.infolist():
        data = source.read(entry.filename)
        if entry.filename == 'fabric.mod.json':
            manifest = json.loads(data)
            assert manifest['entrypoints']['main'].count('dev.aivillages.fabric.E2EObserver') == 1
            manifest['entrypoints']['main'] = [
                'dev.aivillages.fabric.RuntimeAArenaObserver' if entry == 'dev.aivillages.fabric.E2EObserver' else entry
                for entry in manifest['entrypoints']['main']]
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeAObserver')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeALifecycleProbe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeA07Probe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeA08Driver')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeA09Driver')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeASecondaryObserver')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeAStorageProbe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeALeaseProbe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeAJobProbe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeADepositProbe')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeADepositTiming')
            manifest['entrypoints']['main'].append('dev.aivillages.fabric.RuntimeAHarvestProbe')
            data = json.dumps(manifest).encode()
        target.writestr(entry, data)
    for path in out.rglob('*.class'):
        target.write(path, path.relative_to(out).as_posix())
with ZipFile(release) as packaged:
    assert not any(any(name in n for name in ('RuntimeAObserver', 'RuntimeALifecycleProbe', 'RuntimeA07Probe', 'RuntimeA08Driver', 'RuntimeA09Driver', 'RuntimeAArenaObserver', 'RuntimeASecondaryObserver', 'RuntimeAStorageProbe', 'RuntimeALeaseProbe', 'RuntimeAJobProbe', 'RuntimeADepositProbe', 'RuntimeADepositTiming', 'RuntimeAHarvestProbe', 'RuntimeAEntityStorageChecks', 'RuntimeAJobCost', 'RuntimeAObservationLog', 'RuntimeAObservationJson', 'RuntimeAObservationGeometry', 'JournalCostProbe'))
                   for n in packaged.namelist())
assert digest(release) == before
(ROOT / 'build/parallel-a/observer-adaptation.json').write_text(json.dumps({
    'baselinePath': baseline_source.relative_to(ROOT).as_posix(), 'baselineSha256': baseline_sha,
    'baselineRevision': baseline_revision,
    'baselineGitBlob': subprocess.check_output(['git', 'hash-object', baseline_source], cwd=ROOT, text=True).strip(),
    'adaptedSourceSha256': digest(generated), 'releaseSha256': before,
    'secondarySourceSha256': digest(secondary_source), 'secondaryArea': [319,208,63,340,78],
    'observerSha256': digest(observer), 'claim': 'test-only existing chunk reads; unload gate still required',
    'a06ObservationSerialization': 'Exact immutable row encoding on the existing observer writer; full raw snapshots and capture cadence retained',
    'immutableGeometry': 'Coordinates/keys/AABB only; every native block/entity query, original bounds, ordering and capture cadence retained',
    'replacements': replacements,
    'a04ObservationLog': {'enabledOnlyBy': 'COGNITIVECRAFT_A04_PROBE', 'schema': 1,
        'format': 'exact UTF-8 templates with SHA-256 raw Job/run/lease bodies; latest full snapshots unchanged',
        'serialization': 'immutable JSON frame captured on the server thread; full string encoding on the existing observer writer; same cadence and fields',
        'references': 'exact row positions recorded by encoder; compact template is parsed and every reconstructed character is compared with the original; independent scanner/full-frame SHA cross-check and changed-body/prefix/length/missing-body rejection in Java self-test; no second full-frame allocation',
        'writerBuffers': 'one reusable scratch buffer per existing observer writer, at most 4 Mi characters retained; completed Strings remain independent; larger frames are permitted but their buffers are discarded; cadence and complete bytes unchanged',
        'jobEncoding': 'original authorization/query/filter precedes encoding; exact immutable Job identity and complete immutable run/lease value equality; fresh outer fields; immutable child literals in writer; shared 128 rows/16 MiB; exact Gson frame bytes, same values and cadence',
        'sourceSha256': digest(ROOT/'e2e/parallel_a/java/dev/aivillages/fabric/RuntimeAObservationLog.java')}
}, indent=2))
from prepare_support import fresh_probe
probe = fresh_probe(ROOT / 'build/parallel-a/journal-probe')
reference_probe = fresh_probe(ROOT/'build/parallel-a/reference-log-self-test')
subprocess.run([java('java'), '-cp', os.pathsep.join(map(str,[out,*cp])),
                'dev.aivillages.fabric.JournalCostProbe', str(probe)], check=True)
print(json.dumps({'releaseSha256': before, 'observerSha256': digest(observer), 'instrumentation': 'test-only'}))
subprocess.run([java('java'), '-cp', os.pathsep.join(map(str,[out,*cp])),
                'dev.aivillages.fabric.RuntimeAObservationLog',str(reference_probe)],check=True)
subprocess.run([java('java'), '-cp', os.pathsep.join(map(str,[out,*cp])),
                'dev.aivillages.fabric.RuntimeAObservationJson'],check=True)
subprocess.run([java('java'), '-cp', os.pathsep.join(map(str,[out,*cp])),
                'dev.aivillages.fabric.RuntimeAObserver'],check=True)
subprocess.run([java('java'), '-cp', os.pathsep.join(map(str,[out,*cp])),
                'dev.aivillages.fabric.RuntimeAObservationGeometry'],check=True)
with (ROOT/'build/parallel-a/source-audit/instrument-preparations.jsonl').open('a') as record:
    record.write(json.dumps({'releaseSha256':before,'observerSha256':digest(observer),
        'journalProbe':probe.relative_to(ROOT).as_posix(),'referenceLogProbe':reference_probe.relative_to(ROOT).as_posix(),
        'priorProbeDirectoriesPreserved':True})+'\n')
