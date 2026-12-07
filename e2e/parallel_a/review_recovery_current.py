"""Offline inspection of all twelve native cohorts, their original owners and complete test results."""
import argparse,json,math,traceback,xml.etree.ElementTree as ET
from pathlib import Path
from recovery_cases import originals,settled,complete,STAGES
from recovery_fixture import native_saved,prepared_deposit,source_row
from review_harvest_current import sha,manifest
from review_receipt_prefix import journal,regions,entity_uuid,item,block_name
from review_storage_mechanics import review as storage_review
import timing_gate

def read(path):return json.loads(path.read_text())

def modules(repo):
    counts={}
    for module,minimum in (('core',2300),('providers',131),('fabric',110)):
        paths=list((repo/module/'build/test-results/test').glob('TEST-*.xml'));assert paths,('Missing module results',module)
        rows=[ET.parse(path).getroot() for path in paths]
        totals=[sum(int(r.get(k,0)) for r in rows) for k in ('tests','failures','errors','skipped')]
        assert totals[0]>=minimum and totals[1:]==[0,0,0],(module,totals)
        assert all(not r.findall('.//'+tag) for r in rows for tag in ('failure','error','skipped'))
        assert sum(len(r.findall('testcase')) for r in rows)==totals[0]
        counts[module]=totals
    required=[('core','dev.aivillages.core.kernel.CropHarvestGatewayTest',2),
              ('core','dev.aivillages.core.kernel.PickupDelayGatewayTest',2),
              ('core','dev.aivillages.core.kernel.PickupGatewayTest',8),
              ('core','dev.aivillages.core.kernel.runtime.evidence.NativeCropHarvestTest',7),
              ('core','dev.aivillages.core.kernel.runtime.evidence.NativeJoinedDepositTest',9),
              ('core','dev.aivillages.core.kernel.DeliveredUnitRecoveryTest',4),
              ('core','dev.aivillages.core.kernel.HarvestLeasePublicationTest',10),
              ('core','dev.aivillages.core.kernel.LeaseAvailabilityTest',5),
              ('core','dev.aivillages.core.kernel.runtime.evidence.LiveAttemptAuthorityTest',3),
              ('core','dev.aivillages.core.kernel.runtime.evidence.NativeDigestsTest',3),
              ('fabric','dev.aivillages.fabric.FabricLogFootingTest',3),
              ('fabric','dev.aivillages.fabric.runtime.evidence.LiveDropCustodyTest',4),
              ('fabric','dev.aivillages.fabric.runtime.evidence.EntityTrailRecordTest',5),
              ('fabric','dev.aivillages.fabric.runtime.evidence.EntityChunkMembershipStateTest',8),
              ('fabric','dev.aivillages.fabric.runtime.evidence.EntityChunkRemovalStateTest',16)]
    for module,suite,number in required:
        tree=ET.parse(repo/module/'build/test-results/test'/('TEST-'+suite+'.xml')).getroot()
        assert len(tree.findall('testcase'))==number,(suite,'Required regression omitted')
    return counts

def original_row(world,key):
    _,rows=journal(world/'data/cognitivecraft/jobs/v1/state.jsonl')
    matches=[j for j in rows if j.get('id')==key['step']];assert len(matches)==1
    job=matches[0];a=job['attempts'][-1]
    assert job['generation']==a['generation']==key['generation'] and a['id']==key['attempt']
    return job,a

def closed_native_claims(rows,key):
    for row in rows:
        assert row['schema']==1 and row['state'] in {'ACTIVE','RELEASED','EXPIRED','REVOKED','INTERRUPTED'}
        if row['job']==key['step']:
            assert row['world']==key['world'] and row['jobGeneration']==key['generation']
            assert row['state']!='ACTIVE','Original native claim remains active'

def replaced(value):
    assert value['sameClients'] is True
    assert tuple(value['before'][k] for k in ('hostJvmPid','startTicks'))!=tuple(value['after'][k] for k in ('hostJvmPid','startTicks'))

def one(root,case):
    directory=root/'original-cases'/case['id'];result=read(directory/'result.json')
    assert result['originalCase']==case and result['status']=='PASS_ORIGINAL_PENDING_INDEPENDENT_REVIEW',(case['id'],result.get('reason'))
    assert result['nativeOriginalOwnerSettlements']==1
    killed,terminal=(directory/name for name in ('killed-world','terminal-world'))
    assert manifest(killed)==result['killedWorldHashes'] and manifest(terminal)==result['terminalWorldHashes']
    if 'nonparticipantFixture' in result:
        from nonparticipant_fixture import review_world
        review_world(killed,result['nonparticipantFixture'],case)
        review_world(terminal,result['nonparticipantFixture'],case)
    before=native_saved(killed,case['checkpoint'],case);after=native_saved(terminal,case['checkpoint'],case)
    assert before==result['nativeSavedProof'] and before['key']==after['key']==result['key']
    assert {k:v for k,v in before['native'].items() if k!='memberships'}=={k:v for k,v in after['native'].items() if k!='memberships'}
    if case['id']=='W6-003':
        from adoption_clock import check,check_snapshot
        clock=result['adoptionClock'];request=clock['request']
        assert request['key']==before['key']
        from recovery_fixture import marker
        assert request['expected']==marker(before['entry'])
        for phase,restart in [('first',result['firstRestart']),('second',result['adoptionRestart'])]:
            check(clock[phase],request,restart['after'])
            check_snapshot(root,clock[phase])
            assert clock[phase]['originalJob']['request']==result['originalAtCut']['request']
            assert clock[phase]['process']==restart['reader']['process']
            world=directory/('adoption-'+phase+'-world')
            assert manifest(world)==clock[phase+'WorldHashes']
            observed=native_saved(world,'PICKUP',case)
            assert observed['entry']==before['entry'] and observed['key']==before['key']
        assert clock['first']['process']!=clock['second']['process']
        released=clock['released'];assert released['beforeOriginalCancellation']
        assert released['request']['commands']==['tick unfreeze','tick rate 20']
        assert released['ack']['id']==released['request']['id']
        assert released['snapshot']['gameTick']>clock['second']['gameTick']
        assert released['snapshot']['pid']==result['adoptionRestart']['after']['namespaceProcess']['pid']
    if case['id']=='heldout-W6-003':
        from gzip import decompress
        from adoption_clock import check,check_snapshot
        from native_nbt import read_nbt
        from recovery_fixture import marker
        recorded=result['firstSavedPickup'];held=recorded['held'];restart=result['firstRestart']
        check(held,held['request'],restart['after'])
        assert held['request']['case']==case['id'] and held['key']==before['key'] and held['marker']==marker(before['entry'])
        assert held['originalJob']['request']==result['originalAtCut']['request']
        assert held['process']==restart['reader']['process']
        actual=check_snapshot(root,held)
        saved=read_nbt(decompress((killed/'level.dat').read_bytes()))
        assert actual['gameTick']==held['bootGameTick']==saved['Data']['Time']
        released=recorded['released'];assert released['beforeOriginalCancellation']
        assert released['request']['commands']==['tick unfreeze','tick rate 20'] and released['ack']['id']==released['request']['id']
        assert released['snapshot']['gameTick']>held['bootGameTick'] and released['snapshot']['pid']==actual['pid']
    key=before['key'];cut=result['reached'];arm=result['arm']
    assert cut['stage']==arm['stage']==case['checkpoint'] and cut['point']==arm['point']=='RESULT_ACKNOWLEDGED' and cut['token']==arm['token']
    assert cut['commands']==[{'command':'tick freeze','result':1},{'command':'save-all flush','result':1}]
    births=[b for b in cut['membershipBirths'] if b['key']==before['harvest']['intent']['key']];assert len(births)==1 and births[0]['complete']
    birth=births[0];assert birth['actorTrail']['entity']==before['harvest']['intent']['actor']['entity']
    assert {d['entity'] for d in birth['drops']}=={d['entity'] for d in before['harvest']['result']['drops']}
    for drop in birth['drops']:
        assert drop['beforeNativeAdd'] is True
        ref=next(d for d in before['harvest']['result']['drops'] if d['entity']==drop['entity']);assert drop['incarnation']==ref['incarnation']
    assert result['firstRestart']['reader']['membershipBirths']==[], 'Restored data minted a live H execution lineage'
    original=result['originalAtCut'];assert original['state']=='ACTIVE' and original['attempts'][-1].get('terminal') is None
    raw_cut,cut_attempt=original_row(killed,key)
    assert raw_cut['state']=='ACTIVE' and cut_attempt.get('terminal') is None
    interrupted=result['beforeCancellation'];assert interrupted['state']=='INTERRUPTED' and interrupted['attempts'][-1]['uncertain']
    owner=settled(case,original,result['originalAfterSettlement'],key);assert owner==result['owner']
    assert result['afterTerminalRestart']==result['originalAfterSettlement']
    raw_job,raw_attempt=original_row(terminal,key);effects,credit=STAGES[case['checkpoint']]
    assert raw_job['state']=='CANCELLED' and raw_job['children']==[] and raw_job['cancellationOutcome']=='CANCELLED'
    assert not raw_attempt['uncertain'] and raw_attempt['effects']==effects and raw_attempt['credited']==credit
    assert raw_job['allowance']==raw_cut['allowance'] and raw_attempt['allowance']==cut_attempt['allowance']
    assert raw_attempt['executions']==cut_attempt['executions'] and raw_attempt['worker']==cut_attempt['worker']
    assert raw_attempt['terminal']['status']=='CANCELLED'
    # Native journal receipt IDs must be the original owner's actual accounting, including legacy wheat.
    if case['item']=='minecraft:wheat':
        assert len(raw_attempt['receipts'])==1 and raw_attempt['receipts'][0]['id']==before['entry']['result']['cropReceipt']['receipt']
        assert not raw_attempt.get('resourceReceipts',[])
    else:
        receipts=[before['harvest']['result']['receipt']]
        if effects>=2:receipts.append(before['pickup']['result']['receipt'])
        if effects==3:receipts.append(before['deposit']['result']['receipt'])
        assert [r['id'] for r in raw_attempt['resourceReceipts']]==[r['id'] for r in receipts]
        assert [r['stage'] for r in raw_attempt['resourceReceipts']]==list(STAGES)[:effects]
    verification=after['entry']['verification'];assert verification['outcome']=='SAVED_COMPLETE'
    assert not any(l['owner']['job']==key['step'] and l['state']=='ACTIVE' for l in result['claimsAfterSettlement']['runtime']['leases']['leases'])
    _,leases=journal(terminal/'data/cognitivecraft/leases/v1/state.jsonl')
    closed_native_claims(leases,key)
    replaced(result['firstRestart']);replaced(result['terminalRestart'])
    if case['id']=='W6-003':
        replaced(result['adoptionRestart']);replaced(result['settlementCutRestart'])
        assert result['verificationCut']['stage']=='PICKUP' and result['verificationCut']['point']=='VERIFICATION_ACKNOWLEDGED'
        assert manifest(directory/'verification-killed-world')
        pending,_=original_row(directory/'verification-killed-world',key)
        assert pending['state']!='CANCELLED','Settlement re-kill missed the pre-publication boundary'
    assert result['modelCallsBefore']==result['modelCallsAfter']
    return {'originalCase':case,'status':'PASS_INDEPENDENT_ORIGINAL_REVIEW','key':key,'owner':owner,
            'nativeCustodyNoReplay':True,'originalOwnerSettled':True,'nativeProof':{'before':before,'after':after}}

def review_control(root,name):
    directory=root/'controls'/('source-replacement-PICKUP' if name=='unrelated-native-progress' else name)
    r=read(directory/'result.json');world=directory/'terminal-world'
    assert manifest(world)==r['terminalWorldHashes'] and r['modelCallsBefore']==r['modelCallsAfter']
    if 'physicalFixture' in r:
        from recovery_control_fixture import review as fixture_review
        assert r['physicalFixture']['entity']==r['originalAtCut']['attempts'][-1]['worker']['entityId']
        assert r['physicalFixture']['nativeProcess']['namespaceProcess']['releaseSha256']==r['restart']['before']['namespaceProcess']['releaseSha256']
        for phase in ('killed-world','terminal-world'):fixture_review(root,directory/phase,r['originalCase'],r['physicalFixture'])
    if name.startswith('source-replacement-'):
        key=r['originalKey'];job,a=original_row(world,key);assert a['uncertain'] and job['state']!='CANCELLED'
        actual=source_row(world,r['expectedSource']);assert (actual['incarnation'],actual['revision'])!=(r['expectedSource']['incarnation'],r['expectedSource']['revision'])
        assert block_name(world,[r['expectedSource'][k] for k in ('x','y','z')])=='minecraft:air'
    elif name=='unrelated-native-progress':
        other=r['unrelated'];other_job=other['view']['responsibility'];p=native_saved(world,'DEPOSIT',job_id=other_job['id'])
        raw,_=original_row(world,p['key']);assert raw['state']=='SUCCEEDED' and raw['attempts'][-1]['credited']==1
    elif name=='unsaved-pickup-containment':
        _,rows=journal(directory/'killed-world/data/cognitivecraft/pickup-evidence/v1/state.jsonl');assert len(rows)==1 and rows[0].get('result') is None
        job,a=original_row(world,r['key']);assert job['state']!='CANCELLED' and a['uncertain'] and r['settlementClaim'] is False and r['resumedCompletion'] is False
        assert r['reached']['point']=='AFTER_MUTATION' and r['reached']['commands']==[{'command':'tick freeze','result':1}]
    elif name=='two-unit-prepared-no-effect':
        p=prepared_deposit(directory/'killed-world',r['originalCase']);assert p==r['independentNative']
        job,a=original_row(world,r['key']);assert job['state']=='CANCELLED' and not a['uncertain'] and a['effects']==2 and a['credited']==0
        assert [v['stage'] for v in a['resourceReceipts']]==['HARVEST','PICKUP']
        actual=prepared_deposit(world,r['originalCase'])['pickupProof']['native'];expected=p['pickupProof']['native']
        assert {k:v for k,v in actual.items() if k!='memberships'}=={k:v for k,v in expected.items() if k!='memberships'}
    elif name=='two-unit-delivered-remaining-one':
        before=native_saved(directory/'killed-world','DEPOSIT',r['originalCase']);assert before==r['independentNative']
        _,jobs=journal(world/'data/cognitivecraft/jobs/v1/state.jsonl');job=next(j for j in jobs if j.get('id')==r['key']['step'])
        assert job['state']=='SUCCEEDED' and len(job['attempts'])==2 and job['generation']==r['key']['generation']+1
        first,last=job['attempts'];assert first['id']==r['key']['attempt'] and first['credited']==last['credited']==1 and first['effects']==last['effects']==3
        assert not first['uncertain'] and not last['uncertain']
        # The durable attempt request, rather than a driver-supplied count, binds the remaining one.
        assert last['request']['request']['arguments']['amount']['value']==1
        after=native_saved(world,'DEPOSIT',r['originalCase'],job_id=job['id'],attempt_id=last['id'],chest_units=2)
        assert sum(s['count'] for s in after['deposit']['result']['chest']['slots'])==2
        assert first['allowance']['deadline']==last['allowance']['deadline']==job['allowance']['deadline']
        assert all(v<=job['allowance']['maxima'][k] for k,v in job['usage'].items())
        replaced(r['restart']);replaced(r['terminalRestart'])
    else:
        assert r['observedAt']>r['deadline'] and r['originalJob']['allowance']['deadlineEpochMillis']==r['deadline']
        job,a=original_row(world,r['key']);assert job['state']=='CANCELLED' and not a['uncertain']
        assert job['allowance']['deadline']==r['deadline'] and job['generation']==r['key']['generation']

def review_cost(root):
    directory=root/'controls/representative-active-cost';cost=read(directory/'result.json');windows=[read(p) for p in sorted(directory.glob('cost-*.json'))]
    assert len(windows)==cost['windows']==11 and cost['nativeEffects']==33
    ticks=[];capture={'HARVEST':[],'PICKUP':[],'DEPOSIT':[]};cpu={s:[] for s in capture};ack=[]
    for w in windows:
        if (root/'a10-frozen-runtime.json').exists():
            budget=w['compilerBudget']
            assert budget['profile']=='A06' and budget['storageWriterRequired'] is True
            assert budget['applicationWriterThreads'] and budget['serverThreadCpus']==[0] and budget['backgroundCpus']==[1]
            assert any(read(p)==budget for p in root.glob('a10-compiler-budget-*.json'))
        assert w['activeSamples']==[s for s in w['raw']['samples'] if w['start']<=s['time']<=w['end']] and len(w['activeSamples'])>=40
        ticks.extend(w['activeSamples']);metrics=w['metrics']
        capture['HARVEST']+=metrics['HARVEST']['preparationNanos'];capture['PICKUP']+=metrics['PICKUP']['captureNanos'];capture['DEPOSIT']+=metrics['DEPOSIT']['beginNanos']
        for stage in cpu:cpu[stage]+=metrics[stage].get('captureCpuNanos',[])
        for m in metrics.values():ack+=m['acknowledgementNanos']
        world=directory/w['id']/'terminal-world';assert manifest(world)==w['worldHashes']
        assert native_saved(world,'DEPOSIT',w['originalCase'])==w['nativeSaved']
    wheat=next(c for c in read(root/'a06-original-results.json')['cases'] if c['originalCase']['item']=='minecraft:wheat')
    wheat_samples=wheat['reached']['stages']['HARVEST']['metrics']['preparationNanos']
    assert wheat_samples and len(wheat_samples)==cost['requiredWheatSamples']
    capture['HARVEST']+=wheat_samples;cpu['HARVEST']+=wheat['reached']['stages']['HARVEST']['metrics'].get('captureCpuNanos',[])
    # Judged on server-thread CPU time; wall time keeps a stall bound (timing_gate).
    limits={'tickP95Ms':20,'tickP99Ms':40,'captureP99Ms':2}
    tick=timing_gate.tick_cost(ticks);captures={s:timing_gate.capture_cost(v,cpu[s]) for s,v in capture.items()}
    measured={'tick':tick,'capture':captures,'ackMax':max(ack)/1e6}
    assert timing_gate.tick_passes(tick,limits) and all(timing_gate.capture_passes(v,limits) for v in captures.values()) and measured['ackMax']<=30000,measured
    assert cost['status']=='PASS_REPRESENTATIVE_ACTIVE_COST' and cost['warmupExcluded'] is False
    return {'activeTicks':len(ticks),'measuredMillis':measured}

def controls(root):
    required={'source-replacement-HARVEST','source-replacement-PICKUP','source-replacement-DEPOSIT','unrelated-native-progress',
              'unsaved-pickup-containment','two-unit-prepared-no-effect','two-unit-delivered-remaining-one','expired-original-accounting','representative-active-cost'}
    report=read(root/'a06-controls-results.json')
    assert set(report['required'])==required and {r['id'] for r in report['cases']}==required and len(report['cases'])==len(required)
    reviews=[]
    for row in report['cases']:
        name=row['id']
        try:
            details=review_cost(root) if name=='representative-active-cost' else (review_control(root,name) or {})
            assert row['status'].startswith('PASS_'),row.get('reason') or row['status']
            review={'id':name,'status':'PASS_INDEPENDENT_NATIVE_CONTROL',**details}
        except Exception as error:
            review={'id':name,'status':'FAIL_INDEPENDENT_NATIVE_CONTROL','nativeStatus':row['status'],
                    'nativeReason':row.get('reason'),'reason':str(error) or type(error).__name__}
        reviews.append(review)
        print('A06_INDEPENDENT_CONTROL '+json.dumps(review),flush=True)
    passed=all(r['status']=='PASS_INDEPENDENT_NATIVE_CONTROL' for r in reviews)
    status='PASS_INDEPENDENT_REQUIRED_CONTROLS' if passed and report['status']=='PASS_ALL_REQUIRED_NATIVE_CONTROLS' else 'FAIL_REQUIRED_CONTROL_REVIEW'
    return {'status':status,'cases':reviews}

def review(root,repo,out,source):
    out.mkdir(parents=True,exist_ok=True);value={'schema':1,'source':source,'status':'FAIL_REQUIRED_ORIGINAL_REVIEW','originalOwnerSettlements':0,'a06Qualified':False}
    reviews=[];failures=[]
    try:
        cases=originals(repo/'e2e/parallel_a/a06_original_cases.json');plan=read(root/'a06-original-results.json')
        assert plan['plannedCases']==[c['id'] for c in cases] and len(plan['cases'])==12
        metadata=read(root/'metadata.json');assert metadata.get('reviewedHeadCommit',metadata['sourceCommit'])==source and metadata['dirty'] is False
        counts=modules(repo);release=sha(repo/'fabric/build/libs/ai-villages-0.1.0.jar');observer=sha(repo/'build/e2e-driver/observer.jar')
        for game in (root/'server/game',*(root/'clients'/p/'game' for p in ('PlayerA','PlayerB'))):assert sha(game/'mods/ai-villages-0.1.0.jar')==release
        assert sha(root/'server/game/mods/observer.jar')==observer
        admissions=read(root/'independent-admissions.json');assert admissions['nativeAdmissionsCountedAsA06']==0
        if 'seedContinuation' in admissions:
            seed=admissions['seedContinuation'];assert seed['currentSource']==source and seed['importedA06Settlements']==0 and seed['allTwelveMustRunOnCurrentCandidate'] is True
            assert manifest(root/'genuinely-admitted-seed-game/world')==seed['worldHashes']==admissions['worldHashes']
            assert seed['currentReleaseSha256']==release
        assert {a['item'] for a in admissions['admissions'] if a['status']=='PASS'}=={'minecraft:oak_log','minecraft:birch_log','minecraft:wheat'}
        for admission in admissions['admissions']:
            assert admission['callsAfter']['generationCalls']>admission['callsBefore']['generationCalls']
            assert admission['view']['marker']['outcome']=='ADMITTED'
        for case in cases:
            try:
                row=one(root,case)
                result=read(root/'original-cases'/case['id']/'result.json')
                assert result['originalAtCut']['attempts'][-1]['executions'][0]['artifact']['sha256']==admissions['artifacts'][case['capability']['name']]
                reviews.append(row)
            except Exception as error:failures.append({'id':case['id'],'reason':str(error),'trace':traceback.format_exc()})
        value.update(modules=counts,moduleCases=sum(v[0] for v in counts.values()),releaseSha256=release,observerSha256=observer,
                     originalOwnerSettlements=len(reviews),
                     individuallyReviewedOriginalCases=[r['originalCase']['id'] for r in reviews],nativeStorageMechanics=storage_review(root))
        if not failures:
            assert plan['originalStatus']=='PASS_ALL_TWELVE_PENDING_INDEPENDENT_REVIEW' and plan['originalOwnerSettlements']==12
            original_review=complete(cases,reviews)
            value.update(original_review)
            value.update(originalStatus=original_review['status'],status='FAIL_REQUIRED_CONTROL_REVIEW')
        value['controls']=controls(root)
        if value['controls']['status']!='PASS_INDEPENDENT_REQUIRED_CONTROLS':
            failures.extend(r for r in value['controls']['cases'] if r['status']!='PASS_INDEPENDENT_NATIVE_CONTROL')
            if not failures:failures.append({'id':'controls','reason':'Native control campaign summary failed'})
        if not failures:
            value['status']=value['originalStatus']
            value['claim']='Twelve saved originals and their required native controls independently reviewed. Full branch qualification additionally requires every related host regression.'
    except Exception as error:failures.append({'id':'campaign','reason':str(error),'trace':traceback.format_exc()})
    value.update(failures=failures,reviews=reviews)
    (out/'original-cases-review.json').write_text(json.dumps(value,indent=2)+'\n')
    print('A06_ALL_ORIGINAL_REVIEW '+json.dumps({k:v for k,v in value.items() if k not in ('reviews','nativeStorageMechanics')}),flush=True)
    if failures:raise SystemExit(1)
    return value

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('root','repo','out'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--source',required=True);a=p.parse_args();review(a.root,a.repo,a.out,a.source)
if __name__=='__main__':main()
