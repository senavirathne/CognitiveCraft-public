package dev.aivillages.core.kernel.runtime.evidence;

import dev.aivillages.core.kernel.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Consumer;
import static dev.aivillages.core.kernel.runtime.evidence.NativeDeposit.*;

/** Additive v3 D lineage. Old deposits are never upgraded into an H/P proof. */
public final class NativeJoinedDeposit {
    private NativeJoinedDeposit(){}
    public record Prefix(NativePickup.Entry pickup,NativePickup.Trail actorTrail) {
        public Prefix {
            Objects.requireNonNull(pickup);Objects.requireNonNull(actorTrail);
            var p=pickup.result();var old=pickup.intent().actorTrail();
            if(p==null || p.live()!=NativePickup.Live.COMPLETE || p.receipt()==null || p.remaining()!=null
                    || pickup.verification()!=null && pickup.verification().outcome()!=NativePickup.Reconciliation.SAVED_COMPLETE
                    || !old.entity().equals(actorTrail.entity()) || !old.incarnation().equals(actorTrail.incarnation()) || !actorTrail.chunks().containsAll(old.chunks()))
                throw new IllegalArgumentException("Complete original first pickup required");
        }
        void matches(Intent d) {
            var p=pickup.intent();var h=p.harvest().intent();var key=p.key();
            if(d.key().ordinal()!=3 || !d.key().world().equals(key.world()) || !d.key().root().equals(key.root()) || !d.key().step().equals(key.step())
                    || !d.key().attempt().equals(key.attempt()) || d.key().generation()!=key.generation() || !d.origin().equals(h.origin()) || !d.run().equals(h.run())
                    || !d.actor().equals(pickup.result().actor()) || !d.item().equals(h.item()) || d.operation().equals(p.operation()) || d.operation().equals(h.operation())
                    || d.receiptPrefix()==null || !d.receiptPrefix().receipts().equals(List.of(p.harvest().result().receipt(),pickup.result().receipt()))
                    || d.conditions().deadlineEpochMillis()!=p.conditions().deadlineEpochMillis() || d.conditions().jobRevision()<p.conditions().jobRevision()
                    || d.conditions().observedTick()<p.conditions().observedTick() || d.conditions().effectsRemaining()>p.conditions().effectsRemaining()-1
                    || d.conditions().usage().getOrDefault(Budgets.Kind.ATTEMPTED_EFFECTS,0L)!=2 || d.conditions().usage().getOrDefault(Budgets.Kind.COMMITTED_EFFECTS,0L)!=2)
                throw new IllegalArgumentException("Original cumulative H/P/D binding");
            for(var u:pickup.result().usage().entrySet())if(d.conditions().usage().getOrDefault(u.getKey(),0L)<u.getValue())throw new IllegalArgumentException("Deposit usage decreased");
            // A recovered original pickup carries its separately acknowledged native verification.
            // Its new process must obtain valid conditional claims for this same Job and generation.
            // The current native writer checks that authority before preparing and applying D.
            if (pickup.verification() != null) return;
            var prior=new HashMap<UUID,Claim>();p.conditions().claims().forEach(c->prior.put(c.id(),c));
            if(prior.size()!=d.conditions().claims().size())throw new IllegalArgumentException("Original deposit claims changed");
            for(var claim:d.conditions().claims()) {
                var old=prior.get(claim.id());if(old==null || !old.epoch().equals(claim.epoch()) || !old.group().equals(claim.group()) || old.generation()>claim.generation())
                    throw new IllegalArgumentException("Original deposit claim ancestry");
            }
        }
    }
    public static Reconciliation classify(Entry entry,NativePickup.Observation o) {
        return classify(entry,o,rule->{});
    }
    /** A verdict that is not a saved or prepared proof reports the one rule that decided it. */
    public static Reconciliation classify(Entry entry,NativePickup.Observation o,Consumer<String> rule) {
        if(o==null || o.actor()==null || o.source()==null)return refuse(rule,"joined:not-loaded",Reconciliation.WAIT_WORLD);
        var prefix=entry.intent().pickupPrefix();var r=entry.result();
        if(prefix==null)return refuse(rule,"joined:no-prefix",Reconciliation.UNPROVEN);
        boolean prepared=r==null;var p=prefix.pickup();
        var expected=new Marker(entry.token(),entry.intent().digest(),prepared?MarkerPhase.PREPARED:MarkerPhase.RESULT,prepared?"":r.digest());
        var predecessor=new Marker(p.token(),p.intent().digest(),MarkerPhase.RESULT,p.result().digest());
        var cohort=prepared?predecessor:expected;var actor=prepared?entry.intent().actor():r.actor();
        String refused=!o.actor().restoredFromNativeSave()?"joined:actor-not-restored"
                :!o.source().restoredFromNativeSave()?"joined:source-not-restored"
                :!o.actor().participant().equals(actor)?"joined:actor"
                :!o.source().source().equals(p.result().source())?"joined:source"
                :!expected.equals(o.actor().marker())?"joined:actor-marker"
                :!cohort.equals(o.source().marker())?"joined:source-marker"
                :o.drop()!=null?"joined:live-drop"
                :o.actorTrail()==null || o.dropTrail()==null?"joined:trail-missing"
                :!o.actorTrail().restoredFromNativeSave() || !o.dropTrail().restoredFromNativeSave()?"joined:trail-not-restored"
                :!NativePickup.extendsTrail(o.actorTrail().trail(),prefix.actorTrail())?"joined:actor-trail"
                :!o.dropTrail().trail().equals(p.intent().dropTrail())?"joined:drop-trail"
                :!cohort.equals(o.actorTrail().marker())?"joined:actor-trail-marker"
                :!cohort.equals(o.dropTrail().marker())?"joined:drop-trail-marker"
                :null;
        if(refused!=null)return refuse(rule,refused,Reconciliation.UNPROVEN);
        var refs=new ArrayList<NativePickup.Member>();
        o.actorTrail().trail().chunks().forEach(c->refs.add(new NativePickup.Member(NativePickup.Role.ACTOR,prefix.actorTrail().entity(),c)));
        p.intent().dropTrail().chunks().forEach(c->refs.add(new NativePickup.Member(NativePickup.Role.DROP,p.intent().dropTrail().entity(),c)));
        if(o.memberships().size()<refs.size())return refuse(rule,"joined:memberships-loading",Reconciliation.WAIT_WORLD);
        if(o.memberships().size()!=refs.size())return refuse(rule,"joined:memberships-extra",Reconciliation.UNPROVEN);
        var rows=new HashMap<NativePickup.Member,NativePickup.MembershipWitness>();var frames=new HashMap<NativePickup.Chunk,String>();
        for(var row:o.memberships())if(rows.putIfAbsent(row.member(),row)!=null)return refuse(rule,"joined:membership-duplicate",Reconciliation.UNPROVEN);
        for(var ref:refs) {
            var row=rows.get(ref);if(row==null)return refuse(rule,"joined:membership-missing",Reconciliation.UNPROVEN);
            var frame=frames.putIfAbsent(ref.chunk(),row.frameDigest());if(frame!=null&&!frame.equals(row.frameDigest()))return refuse(rule,"joined:frame-torn",Reconciliation.TORN_PARTICIPANTS);
            boolean isActor=ref.role()==NativePickup.Role.ACTOR;boolean present=isActor&&ref.chunk().equals(o.actorTrail().trail().current());
            var incarnation=isActor?actor.incarnation():p.intent().dropTrail().incarnation();
            long revision=isActor?actor.revision():p.intent().harvest().result().drops().getFirst().revision();
            String torn=!row.restoredFromNativeSave()?"joined:membership-not-restored"
                    :!cohort.equals(row.marker())?"joined:membership-marker"
                    :!row.incarnation().equals(incarnation)?"joined:membership-incarnation"
                    :row.revision()!=revision?"joined:membership-revision"
                    :row.savedPresent()!=present || row.currentPresent()!=present?"joined:membership-presence"
                    :null;
            if(torn!=null)return refuse(rule,torn,Reconciliation.TORN_PARTICIPANTS);
        }
        if(prepared)return Reconciliation.PREPARED_NO_EFFECT;
        return r.live()==Live.COMPLETE?Reconciliation.SAVED_COMPLETE:r.live()==Live.NO_EFFECT?Reconciliation.SAVED_NO_EFFECT:refuse(rule,"joined:partial",Reconciliation.PARTIAL_UNRESOLVED);
    }
    static Map<String,Object> encode(Prefix prefix) {
        return Map.of("pickup",NativePickup.boundedEntryRow(prefix.pickup()),"actorTrail",NativePickup.trail(prefix.actorTrail()));
    }
    static Prefix decode(Map<String,Object> row) {
        keys(row,Set.of("pickup","actorTrail"));
        return new Prefix(NativePickup.decode(StrictJson.canonical(object(row,"pickup")).getBytes(StandardCharsets.UTF_8)),NativePickup.trail(object(row,"actorTrail")));
    }
}
