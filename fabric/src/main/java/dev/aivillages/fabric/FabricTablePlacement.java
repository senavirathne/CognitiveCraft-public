package dev.aivillages.fabric;

import java.util.*;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import dev.aivillages.core.kernel.*;
import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.Reason;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.*;
import net.minecraft.world.item.context.BlockPlaceContext;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.*;

/** Table-only server-thread survival placement; no inventory, site-search or recovery owner. */
final class FabricTablePlacement {
    private final ServerLevel level;private final FabricGatewayWorld world;
    FabricTablePlacement(ServerLevel level,FabricGatewayWorld world){this.level=level;this.world=world;}
    PlacementTransaction.Mutation withdraw(ActorRef actor,PlacementTransaction.Preflight captured,String custody,String sourceFingerprint,RecipeTransaction.HostObserver observer) {
        if(observer==null || observer==RecipeTransaction.HostObserver.NONE)return withdraw(actor,captured,custody,sourceFingerprint);
        return new FabricHostObservations(level,world).call(actor,captured.source(),null,captured.target(),"WITHDRAW",captured.siteFingerprint(),observer,
                ()->withdraw(actor,captured,custody,sourceFingerprint),FabricHostObservations::placement);
    }
    PlacementTransaction.Mutation place(ActorRef actor,PlacementTransaction.Preflight captured,String custody,String sourceFingerprint,RecipeTransaction.HostObserver observer) {
        if(observer==null || observer==RecipeTransaction.HostObserver.NONE)return place(actor,captured,custody,sourceFingerprint);
        return new FabricHostObservations(level,world).call(actor,captured.source(),null,captured.target(),"PLACE",captured.siteFingerprint(),observer,
                ()->place(actor,captured,custody,sourceFingerprint),FabricHostObservations::placement);
    }
    private record Site(String fingerprint,Reason reason,String guard,UUID collider) {
        boolean pending(){return collider!=null;}
    }
    private Site blockedSite(String guard,Reason reason){return new Site("",reason,guard,null);}
    private record Guard(Reason reason,boolean pending,UUID collider) { }
    private Guard blocked(ActorRef actor,PlacementTransaction.Preflight captured,String stage,String guard,Reason reason){
        return new Guard(denied(actor,captured,stage,guard,reason),false,null);
    }
    private Guard waiting(ActorRef actor,PlacementTransaction.Preflight captured,String stage,String guard,UUID collider){
        denied(actor,captured,stage,guard,Reason.TARGET_UNAVAILABLE);return new Guard(null,true,collider);
    }
    private Reason denied(ActorRef actor,PlacementTransaction.Preflight captured,String stage,String guard,Reason reason){
        if(Boolean.getBoolean("cognitivecraft.gametest.trace")){
            var v=world.recipeActor(actor);var target=captured==null?null:captured.target();
            System.out.println("RB006B_GUARD stage="+stage+" guard="+guard+" reason="+reason
                    +" actor="+actor.entityId()+" position="+(v==null?"unavailable":v.position())
                    +" onGround="+(v!=null && v.onGround())+" controlled="+(v!=null && GatewayControl.controls(v))
                    +" motion="+(v==null?"unavailable":v.getDeltaMovement())
                    +" target="+target+" source="+(captured==null?null:captured.source())
                    +" distanceSquared="+(v==null || target==null?"unavailable":v.distanceToSqr(target.x()+.5,target.y()+.5,target.z()+.5)));
        }
        return reason;
    }
    private List<BlockPos> cells(BlockPos target){
        var result=new LinkedHashSet<BlockPos>();result.add(target);result.add(target.below());
        for(Direction direction:List.of(Direction.NORTH,Direction.SOUTH,Direction.WEST,Direction.EAST)){
            var foot=target.relative(direction);result.add(foot);result.add(foot.above());result.add(foot.below());
        }
        return List.copyOf(result);
    }
    private boolean support(BlockPos p){var state=level.getBlockState(p);
        return state.isFaceSturdy(level,p,Direction.UP) && state.getFluidState().isEmpty()
                && !state.is(Blocks.MAGMA_BLOCK) && !state.is(Blocks.CACTUS) && !state.is(Blocks.CAMPFIRE) && !state.is(Blocks.SOUL_CAMPFIRE);
    }
    /** The placement move steps the actor off its reserved site, so its own body obstructs only the placement itself. */
    private Site site(ActorRef actor,FacilityRef target){return site(actor,target,false);}
    private Site site(ActorRef actor,FacilityRef target,boolean actorObstructs){
        var v=world.recipeActor(actor);if(v==null)return blockedSite("site-actor",Reason.ACTOR_UNAVAILABLE);
        if(!target.dimension().equals(actor.dimension()))return blockedSite("site-dimension",Reason.TARGET_INVALID);
        var p=new BlockPos(target.x(),target.y(),target.z());var cells=cells(p);
        if(cells.size()!=14 || level.isOutsideBuildHeight(p))return blockedSite("site-bounds",Reason.TARGET_INVALID);
        var tokens=new StringBuilder();
        for(var cell:cells){
            if(!world.loadedForDiscovery(cell))return blockedSite("site-unloaded:"+cell,Reason.TARGET_UNAVAILABLE);
            if(!world.discoverable(actor,cell,Effect.PLACE))return blockedSite("site-authority:"+cell,Reason.AUTHORITY_DENIED);
            String token=FabricFacilityIdentity.capture(level,cell);if(token==null)return blockedSite("site-identity:"+cell,Reason.BUDGET_EXHAUSTED);
            tokens.append(cell.asLong()).append(':').append(level.getBlockState(cell)).append(':').append(token).append(';');
        }
        if(!level.getBlockState(p).isAir())return blockedSite("site-block",Reason.TARGET_INVALID);
        if(!level.getFluidState(p).isEmpty())return blockedSite("site-fluid",Reason.TARGET_INVALID);
        if(!support(p.below()))return blockedSite("site-support",Reason.TARGET_INVALID);
        boolean working=false;
        for(Direction direction:List.of(Direction.NORTH,Direction.SOUTH,Direction.WEST,Direction.EAST)){
            var foot=p.relative(direction);
            if(level.getBlockState(foot).isAir() && level.getBlockState(foot.above()).isAir()
                    && level.getFluidState(foot).isEmpty() && level.getFluidState(foot.above()).isEmpty() && support(foot.below()))working=true;
        }
        if(!working)return blockedSite("site-standing-space",Reason.TARGET_UNAVAILABLE);
        var fingerprint=RecipeTransaction.fingerprint(tokens.toString());
        var collisions=level.getEntities((Entity)null,new AABB(p),e->e.isAlive() && !e.isSpectator() && (actorObstructs || e!=v));
        if(!collisions.isEmpty())return new Site(fingerprint,Reason.TARGET_UNAVAILABLE,"site-collision:"+collisions.stream().limit(8).map(e->e.getUUID()+"@"+e.position()).toList(),collisions.getFirst().getUUID());
        return new Site(fingerprint,null,"ready",null);
    }
    dev.aivillages.core.kernel.WorldReferenceDiscovery.ProvisioningSiteSample observeSite(ActorRef actor,FacilityRef target) {
        var checked=site(actor,target);
        var status=checked.reason()==null && !checked.pending()?ObservationStatus.PRESENT:
                !checked.pending() && (checked.reason()==Reason.TARGET_UNAVAILABLE || checked.reason()==Reason.ACTOR_UNAVAILABLE
                        || checked.reason()==Reason.BUDGET_EXHAUSTED)?ObservationStatus.UNKNOWN:ObservationStatus.ABSENT;
        return new dev.aivillages.core.kernel.WorldReferenceDiscovery.ProvisioningSiteSample(status,
                status==ObservationStatus.PRESENT || checked.pending()?checked.fingerprint():status==ObservationStatus.UNKNOWN?"unknown-site":"ineligible-site",
                dev.aivillages.core.kernel.WorldReferenceDiscovery.SITE_WORK,checked.pending());
    }
    PlacementTransaction.Preflight preflight(ValidatedRequest bound){
        if(!CraftingTablePlacement.valid(bound.request()))return PlacementTransaction.Preflight.blocked(Reason.REQUEST_INVALID);
        var actor=((ActorValue)bound.request().arguments().get("actor")).value();var source=((ContainerValue)bound.request().arguments().get("source")).value();
        var target=CraftingTablePlacement.target(bound.request());var checked=site(actor,target);
        if(checked.reason()!=null && !checked.pending())return PlacementTransaction.Preflight.blocked(checked.reason());
        var p=new BlockPos(source.x(),source.y(),source.z());
        if(!world.loadedForDiscovery(p))return PlacementTransaction.Preflight.blocked(Reason.TARGET_UNAVAILABLE);
        if(!world.discoverable(actor,p,Effect.WITHDRAW))return PlacementTransaction.Preflight.blocked(Reason.AUTHORITY_DENIED);
        Villager v=world.recipeActor(actor);Container from=world.recipeContainer(source);
        if(from==null)return PlacementTransaction.Preflight.blocked(Reason.TARGET_UNAVAILABLE);
        if(from.getContainerSize()>128 || v.getInventory().getContainerSize()>8)return PlacementTransaction.Preflight.blocked(Reason.BUDGET_EXHAUSTED);
        for(int i=0;i<v.getInventory().getContainerSize();i++){var item=v.getInventory().getItem(i);if(item.is(Items.CRAFTING_TABLE) && !FabricRecipeTransactions.plain(item,Items.CRAFTING_TABLE))return PlacementTransaction.Preflight.blocked(Reason.TARGET_INVALID);}
        long items=0;
        String identity=FabricRecipeTransactions.identity(source,from);
        PlacementTransaction.HeldTable held=null;
        if(bound.request().heldTable()) {
            var inventory=v.getInventory();
            int input=-1,empty=-1;
            for(int slot=0;slot<inventory.getContainerSize();slot++) {
                var item=inventory.getItem(slot);
                if(input<0 && FabricRecipeTransactions.plain(item,Items.CRAFTING_TABLE))input=slot;
                if(empty<0 && item.isEmpty())empty=slot;
            }
            if(input<0)return PlacementTransaction.Preflight.blocked(Reason.RESOURCE_MISSING);
            if(empty<0 || !inventory.canPlaceItem(empty,new ItemStack(Items.CRAFTING_TABLE)))
                return PlacementTransaction.Preflight.blocked(Reason.TARGET_UNAVAILABLE);
            held=new PlacementTransaction.HeldTable(input,empty,inventory.getItem(input).getCount());
            identity=held.identity(actor);items=1;
        } else {
            for(int i=0;i<from.getContainerSize();i++){var item=from.getItem(i);if(item.is(Items.CRAFTING_TABLE)){
                if(!FabricRecipeTransactions.plain(item,Items.CRAFTING_TABLE))return PlacementTransaction.Preflight.blocked(Reason.TARGET_INVALID);items=Math.addExact(items,item.getCount());}}
            if(FabricRecipeTransactions.insert(FabricRecipeTransactions.copy(v.getInventory()),v.getInventory(),new ItemStack(Items.CRAFTING_TABLE))==null)return PlacementTransaction.Preflight.blocked(Reason.TARGET_UNAVAILABLE);
        }
        var captured=new PlacementTransaction.Preflight(ObservationStatus.PRESENT,items,from.getContainerSize(),identity,
                FabricRecipeTransactions.fingerprint(from),FabricRecipeTransactions.fingerprint(v.getInventory()),checked.fingerprint(),
                target,source,null,checked.pending(),held);
        if(checked.pending())denied(actor,captured,"observe",checked.guard(),checked.reason());
        return captured;
    }
    private Guard guard(ActorRef actor,PlacementTransaction.Preflight captured,String custody,String sourceFingerprint,boolean sourceReach,String stage){
        Villager v=world.recipeActor(actor);
        if(v==null)return blocked(actor,captured,stage,"actor-unavailable",Reason.ACTOR_UNAVAILABLE);
        if(!GatewayControl.controls(v))return blocked(actor,captured,stage,"actor-control",Reason.ACTOR_UNAVAILABLE);
        if(captured==null || captured.source()==null || captured.target()==null)
            return blocked(actor,captured,stage,"missing-observation",captured==null || captured.reason()==null
                    ?Reason.STALE_OBSERVATION:captured.reason());
        var source=captured.source();var p=new BlockPos(source.x(),source.y(),source.z());
        if(!world.loadedForDiscovery(p))return blocked(actor,captured,stage,"source-unloaded",Reason.TARGET_UNAVAILABLE);
        if(!world.discoverable(actor,p,Effect.WITHDRAW))return blocked(actor,captured,stage,"source-authority",Reason.AUTHORITY_DENIED);
        Container from=world.recipeContainer(source);if(from==null)return blocked(actor,captured,stage,"source-container",Reason.TARGET_UNAVAILABLE);
        String identity=captured.heldTable()==null?FabricRecipeTransactions.identity(source,from):captured.heldTable().identity(actor);
        if(!identity.equals(captured.sourceIdentity()))return blocked(actor,captured,stage,"source-identity",Reason.STALE_OBSERVATION);
        if(!FabricRecipeTransactions.fingerprint(from).equals(sourceFingerprint))return blocked(actor,captured,stage,"source-stock",Reason.STALE_OBSERVATION);
        if(!FabricRecipeTransactions.fingerprint(v.getInventory()).equals(custody))return blocked(actor,captured,stage,"actor-custody",Reason.STALE_OBSERVATION);
        var checked=site(actor,captured.target(),stage.equals("place"));
        if(checked.reason()!=null && !checked.pending())return blocked(actor,captured,stage,checked.guard(),checked.reason());
        if(!checked.fingerprint().equals(captured.siteFingerprint()))return blocked(actor,captured,stage,"site-identity",Reason.STALE_OBSERVATION);
        // Physics and another live entity may change between MOVE and this call.
        // Wait without movement, mutation or a new witness; every physical attempt rechecks all fences.
        if(!v.onGround())return waiting(actor,captured,stage,"actor-not-standing",null);
        if(sourceReach && !world.recipeReach(v,p))return blocked(actor,captured,stage,"source-reach",Reason.TARGET_UNAVAILABLE);
        if(checked.pending())return waiting(actor,captured,stage,checked.guard(),checked.collider());
        return new Guard(null,false,null);
    }
    PlacementTransaction.Mutation withdraw(ActorRef actor,PlacementTransaction.Preflight captured,String custody,String sourceFingerprint){
        var checked=guard(actor,captured,custody,sourceFingerprint,true,"withdraw");
        if(checked.pending())return PlacementTransaction.Mutation.waiting();
        if(checked.reason()!=null)return PlacementTransaction.Mutation.blocked(checked.reason());
        var v=world.recipeActor(actor);var from=world.recipeContainer(captured.source());
        if(captured.heldTable()!=null) {
            var selection=captured.heldTable();var inventory=v.getInventory();var next=FabricRecipeTransactions.copy(inventory);
            var actual=next.get(selection.inputSlot());
            if(!FabricRecipeTransactions.plain(actual,Items.CRAFTING_TABLE) || actual.getCount()!=selection.inputCount()
                    || !next.get(selection.placementSlot()).isEmpty()
                    || !inventory.canPlaceItem(selection.placementSlot(),actual))
                return PlacementTransaction.Mutation.blocked(Reason.STALE_OBSERVATION);
            next.set(selection.inputSlot(),actual.getCount()==1?ItemStack.EMPTY:actual.copyWithCount(actual.getCount()-1));
            next.set(selection.placementSlot(),actual.copyWithCount(1));
            FabricRecipeTransactions.apply(inventory,next);
            return new PlacementTransaction.Mutation(1,0,false,custody,FabricRecipeTransactions.fingerprint(inventory),sourceFingerprint,"",null);
        }
        var next=FabricRecipeTransactions.copy(from);
        var actual=next.stream().filter(i->FabricRecipeTransactions.plain(i,Items.CRAFTING_TABLE)).findFirst().orElse(ItemStack.EMPTY);
        if(actual.isEmpty() || !FabricRecipeTransactions.remove(next,Items.CRAFTING_TABLE,1))return PlacementTransaction.Mutation.blocked(Reason.RESOURCE_MISSING);
        var held=FabricRecipeTransactions.insert(FabricRecipeTransactions.copy(v.getInventory()),v.getInventory(),actual.copyWithCount(1));
        if(held==null)return PlacementTransaction.Mutation.blocked(Reason.TARGET_UNAVAILABLE);
        FabricRecipeTransactions.apply(from,next);FabricRecipeTransactions.apply(v.getInventory(),held);
        return new PlacementTransaction.Mutation(1,0,false,custody,FabricRecipeTransactions.fingerprint(v.getInventory()),FabricRecipeTransactions.fingerprint(from),"",null);
    }
    PlacementTransaction.Mutation place(ActorRef actor,PlacementTransaction.Preflight captured,String custody,String sourceFingerprint){
        return tryPlace(actor,captured,custody,sourceFingerprint,null);
    }
    PlacementTransaction.Mutation tryPlace(ActorRef actor,PlacementTransaction.Preflight captured,String custody,
            String sourceFingerprint,Consumer<BooleanSupplier> waitWhile){
        var checked=guard(actor,captured,custody,sourceFingerprint,false,"place");
        if(checked.pending()){
            UUID blocker=checked.collider();
            if(blocker!=null && waitWhile!=null){
                var target=captured.target();
                var box=new AABB(new BlockPos(target.x(),target.y(),target.z()));
                // Keep only identity and geometry. Departure, unloading or replacement all
                // return to the full site, custody, source and reach checks before use.
                waitWhile.accept(()->{
                    var entity=level.getEntity(blocker);
                    return entity!=null && entity.isAlive() && !entity.isSpectator() && entity.getBoundingBox().intersects(box);
                });
            }
            return PlacementTransaction.Mutation.waiting();
        }
        if(checked.reason()!=null)return PlacementTransaction.Mutation.blocked(checked.reason());
        var v=world.recipeActor(actor);var target=captured.target();var p=new BlockPos(target.x(),target.y(),target.z());
        if(!world.recipeReach(v,p))return PlacementTransaction.Mutation.blocked(denied(actor,captured,"place","target-reach",Reason.TARGET_UNAVAILABLE));
        ItemStack actual=ItemStack.EMPTY;
        if(captured.heldTable()!=null) {
            var held=v.getInventory().getItem(captured.heldTable().placementSlot());
            if(FabricRecipeTransactions.plain(held,Items.CRAFTING_TABLE) && held.getCount()==1)actual=held;
        } else for(int i=0;i<v.getInventory().getContainerSize();i++){var stack=v.getInventory().getItem(i);if(FabricRecipeTransactions.plain(stack,Items.CRAFTING_TABLE)){actual=stack;break;}}
        if(actual.isEmpty() || !(actual.getItem() instanceof BlockItem item) || item.getBlock()!=Blocks.CRAFTING_TABLE)return PlacementTransaction.Mutation.blocked(Reason.RESOURCE_MISSING);
        int before=actual.getCount();Reason failure=null;var support=p.below();
        var hit=new BlockHitResult(new Vec3(p.getX()+.5,p.getY(),p.getZ()+.5),Direction.UP,support,false);
        var context=new BlockPlaceContext(level,null,InteractionHand.MAIN_HAND,actual,hit) { };
        try{item.place(context);}catch(RuntimeException uncertain){failure=Reason.ACTION_FAILED;}
        int consumed=before-actual.getCount();boolean placed=level.getBlockState(p).is(Blocks.CRAFTING_TABLE);
        String identity=placed?FabricFacilityIdentity.capture(level,p):"";
        if(consumed<0 || consumed>1 || identity==null)failure=Reason.STALE_OBSERVATION;
        if(!placed || consumed!=1)failure=failure==null?Reason.ACTION_FAILED:failure;
        v.getInventory().setChanged();
        return new PlacementTransaction.Mutation(0,Math.max(0,Math.min(consumed,1)),placed,custody,FabricRecipeTransactions.fingerprint(v.getInventory()),"",identity==null?"":identity,failure);
    }
}
