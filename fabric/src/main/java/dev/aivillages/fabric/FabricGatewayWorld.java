package dev.aivillages.fabric;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import dev.aivillages.core.kernel.PlacementTransaction;
import dev.aivillages.fabric.mixin.PathNavigationAccessor;
import dev.aivillages.core.kernel.Contracts.*;
import dev.aivillages.core.kernel.Outcomes.Reason;
import dev.aivillages.core.kernel.SurvivalGateway;
import dev.aivillages.core.kernel.RecipeTransaction.ChoiceAuthority;
import dev.aivillages.core.kernel.RecipeTransaction.ChoicePhase;
import dev.aivillages.core.kernel.production.RecipeChoice;
import dev.aivillages.core.kernel.production.RecipeSources;
import dev.aivillages.core.kernel.production.planning.PlanningModel;
import dev.aivillages.core.kernel.ResourceDelivery;
import dev.aivillages.core.kernel.SurvivalGateway.*;
import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.Container;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.entity.npc.villager.Villager;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.CropBlock;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.state.properties.ChestType;
import net.minecraft.world.level.block.entity.BarrelBlockEntity;
import net.minecraft.world.level.block.entity.BaseContainerBlockEntity;
import net.minecraft.world.level.block.entity.ChestBlockEntity;
import net.minecraft.world.level.block.entity.RandomizableContainerBlockEntity;
import net.minecraft.world.level.gamerules.GameRules;
import net.minecraft.world.level.pathfinder.Path;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;

/** Minecraft 26.3 server-thread adapter. It never requests an unloaded chunk. */
public final class FabricGatewayWorld implements SurvivalGateway.WorldAccess {
    @FunctionalInterface public interface EffectFence {
        boolean blocked(ValidatedRequest request, Effect effect, Cell target, UUID controlledRun);
    }
    private EffectFence effectFence = (request, effect, target, controlledRun) -> false;
    /** Composition-owned, derived Jobs exclusion. It cannot grant native permission or mutate state. */
    public void effectFence(EffectFence fence) { effectFence = Objects.requireNonNull(fence); }
    private final ServerLevel level;
    private final Map<UUID, MovementTravel> movementTravel = new HashMap<>();
    private final Map<UUID, Route> routes = new HashMap<>();
    private final Map<UUID,Long> recipeSettled=new HashMap<>();
    private final FabricRecipeTransactions recipeTransactions;
    private final FabricTablePlacement tablePlacement;
    private static final int MAX_PATH_NODES = 128;
    private static final double SOURCE_APPROACH_DISTANCE_SQUARED = 0.64;
    private static final double OAK_APPROACH_DISTANCE_SQUARED = 1.15 * 1.15;
    private static final double OAK_SETTLED_MOTION_SQUARED = 0.01 * 0.01;
    private static final double INTERACTION_REACH = 2.5;
    private static final double[] LOG_INTERACTION_HEIGHTS = {0.5,0.125,0.875};
    // Preparation recognizes the same actual-item range as native pickup; it
    // must not demand a standing cell under a low ceiling for reachable loot.
    private static final double OAK_DROP_APPROACH_DISTANCE_SQUARED = 2.5 * 2.5;
    private static final class Route {
        final BlockPos target;
        final UUID runId;
        final NavigationRoute policy;
        final boolean sourceApproach;
        final boolean solidApproach;
        final boolean dropApproach;
        final BlockPos reserved;
        final BlockPos additional;
        BlockPos approachTarget;
        BlockPos settledCell;
        long settledSince = -1;
        long brakedAt = -1;
        boolean endpointRefined;
        Route(BlockPos target, UUID runId, boolean sourceApproach, boolean solidApproach, boolean dropApproach,BlockPos reserved,BlockPos additional,
              List<NavigationRoute.Approach> resourceApproaches) {
            this.target = target;
            this.runId = runId;
            this.sourceApproach = sourceApproach;
            this.solidApproach = solidApproach;
            this.dropApproach = dropApproach;
            this.reserved = reserved;
            this.additional = additional;
            List<NavigationRoute.Approach> samples = new ArrayList<>(8);
            if(resourceApproaches!=null)samples.addAll(resourceApproaches);
            // Wheat source goals remain inside the selected crop cell. Owned oak
            // loot also permits four adjacent standing cells when its own cell
            // is too low or its actual item ray is occluded.
            if (resourceApproaches==null && sourceApproach) samples.add(new NavigationRoute.Approach(
                    target.getX(), target.getY(), target.getZ()));
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) {
                if (resourceApproaches==null && (dropApproach ? Math.abs(dx) + Math.abs(dz) == 1
                        : !sourceApproach && (solidApproach ? Math.abs(dx) + Math.abs(dz) == 1 : dx != 0 || dz != 0))) {
                    double ox=reserved!=null && solidApproach ? .25*dx : 0;
                    double oz=reserved!=null && solidApproach ? .25*dz : 0;
                    samples.add(new NavigationRoute.Approach(target.getX()+dx,target.getY(),target.getZ()+dz,ox,oz));
                }
            }
            if(reserved!=null)samples.removeIf(p->p.x()==reserved.getX() && p.y()==reserved.getY() && p.z()==reserved.getZ());
            this.policy = new NavigationRoute(samples);
        }
    }
    record NavigationSummary(UUID actor, int attempts, int calls, String reason, boolean endpointRefined) { }
    private NavigationSummary lastNavigationSummary;
    NavigationSummary lastNavigationSummary() { return lastNavigationSummary; }
    public FabricGatewayWorld(ServerLevel level) {
        this.level = java.util.Objects.requireNonNull(level);recipeTransactions=new FabricRecipeTransactions(level,this);tablePlacement=new FabricTablePlacement(level,this);
    }
    @Override public dev.aivillages.core.kernel.PlacementTransaction.Preflight placementPreflight(ValidatedRequest request){return tablePlacement.preflight(request);}
    @Override public dev.aivillages.core.kernel.PlacementTransaction.Mutation withdrawTableItem(ActorRef actor,dev.aivillages.core.kernel.PlacementTransaction.Preflight captured,String custody,String source){return tablePlacement.withdraw(actor,captured,custody,source);}
    @Override public PlacementTransaction.Mutation placeTable(ActorRef actor,PlacementTransaction.Preflight captured,
            String custody,String source,Consumer<BooleanSupplier> waitWhile) {
        return tablePlacement.tryPlace(actor,captured,custody,source,waitWhile);
    }
    @Override public dev.aivillages.core.kernel.PlacementTransaction.Mutation placeTable(ActorRef actor,dev.aivillages.core.kernel.PlacementTransaction.Preflight captured,String custody,String source){return tablePlacement.place(actor,captured,custody,source);}
    boolean installedRecipe(String key) { return recipeTransactions.installed(key); }

    Villager recipeActor(ActorRef actor) {
        Villager v=villager(actor);return v!=null && loaded(v.blockPosition()) ? v : null;
    }
    boolean awaitingRecipeLanding(ActorRef actor, UUID run) {
        Villager v=recipeActor(actor);
        return v!=null && !v.onGround() && GatewayControl.holds(v,run);
    }
    Container recipeContainer(ContainerRef ref) {
        return ref.dimension().equals(dimension()) && loaded(new BlockPos(ref.x(),ref.y(),ref.z()))
                ? oakBox(new BlockPos(ref.x(),ref.y(),ref.z())) : null;
    }
    boolean recipeReach(Villager v,BlockPos p) {return canReach(v,p) && level.mayInteract(v,p);}
    dev.aivillages.core.kernel.WorldReferenceDiscovery.ProvisioningSiteSample tableSite(ActorRef actor,ContainerRef source,
            ContainerRef destination,FacilityRef site) {
        var cell=new ContainerRef(site.dimension(),site.x(),site.y(),site.z());
        if(cell.equals(source) || cell.equals(destination))return new dev.aivillages.core.kernel.WorldReferenceDiscovery.ProvisioningSiteSample(
                ObservationStatus.ABSENT,"storage-cell",dev.aivillages.core.kernel.WorldReferenceDiscovery.SITE_WORK);
        return tablePlacement.observeSite(actor,site);
    }
    ServerLevel level() { return level; }
    String recipeContainerFingerprint(ContainerRef ref) {
        Container c=recipeContainer(ref);return c==null ? "" : FabricRecipeTransactions.fingerprint(c);
    }
    PlanningModel.RecipeProfile describeChoice(CapabilityId capability, PlanningModel.Cost allowance) {
        return recipeTransactions.describeChoice(capability,allowance);
    }
    RecipeChoice selectActivityChoice(ValidatedRequest request, ChoiceAuthority authority, RecipeSources sources) {
        return recipeTransactions.selectProposal(request,authority,sources);
    }
    Reason validateActivityChoice(ValidatedRequest request, RecipeChoice choice, ChoiceAuthority authority, RecipeSources sources) {
        try {
            recipeTransactions.validateProposal(request,choice,authority,sources);
            return null;
        } catch(FabricConcreteRecipeChoices.Refused refused) {
            return refused.reason;
        } catch(IllegalArgumentException invalid) {
            return Reason.REQUEST_INVALID;
        }
    }
    FabricConcreteRecipeChoices.Context prepareChoice(ValidatedRequest request, RecipeChoice choice, int batch, UUID run,
                                                       ChoiceAuthority authority, RecipeSources sources) {
        return recipeTransactions.prepareChoice(request,choice,batch,run,authority,sources);
    }
    FabricConcreteRecipeChoices.Result executeChoice(FabricConcreteRecipeChoices.Context context, ChoicePhase phase) {
        return recipeTransactions.executeChoice(context,phase);
    }
    FabricConcreteRecipeChoices.Context prepareSeparatedChoice(ValidatedRequest request,RecipeChoice choice,int batch,UUID run,
            ChoiceAuthority authority,RecipeSources sources,ContainerRef physicalSource) {
        return recipeTransactions.prepareSeparatedChoice(request,choice,batch,run,authority,sources,physicalSource);
    }
    FabricConcreteRecipeChoices.Result withdrawChoiceSource(FabricConcreteRecipeChoices.Context context,ContainerRef source,boolean last) {
        return recipeTransactions.withdrawChoiceSource(context,source,last);
    }
    FabricConcreteRecipeChoices.Context continueRecipeDeposit(ValidatedRequest request, RecipeChoice choice, int batch, UUID run,
            ChoiceAuthority authority, RecipeSources sources, RecipeChoice.FacilityBinding currentFacility) {
        return recipeTransactions.continueRecipeDeposit(request, choice, batch, run, authority, sources, currentFacility);
    }
    @Override public java.util.function.BooleanSupplier watchIntermediate(ContainerRef target) {
        var box = recipeContainer(target);
        if (box == null || box.getContainerSize() > 128) return () -> false;
        var stacks = new ItemStack[box.getContainerSize()];
        for (int i = 0; i < stacks.length; i++) stacks[i] = box.getItem(i);
        String fingerprint = FabricRecipeTransactions.fingerprint(box);
        return () -> {
            if (recipeContainer(target) != box || box.getContainerSize() != stacks.length) return false;
            for (int i = 0; i < stacks.length; i++) if (box.getItem(i) != stacks[i]) return false;
            return fingerprint.equals(FabricRecipeTransactions.fingerprint(box));
        };
    }
    @Override public dev.aivillages.core.kernel.RecipeTransaction.Preflight recipePreflight(ValidatedRequest request) {
        return recipeTransactions.preflight(request);
    }
    dev.aivillages.core.kernel.RecipeTransaction.Preflight futureFacilityRecipe(ValidatedRequest request){return recipeTransactions.futureFacilityPreflight(request);}
    @Override public dev.aivillages.core.kernel.RecipeTransaction.Mutation withdrawRecipeInput(ActorRef actor,ContainerRef source,
            dev.aivillages.core.kernel.RecipeTransaction.Preflight captured,String custody,String sourceFingerprint) {
        return recipeTransactions.withdraw(actor,source,captured,custody,sourceFingerprint);
    }
    @Override public dev.aivillages.core.kernel.RecipeTransaction.Mutation craftRecipe(ActorRef actor,
            dev.aivillages.core.kernel.RecipeTransaction.Preflight captured,String custody) {
        return recipeTransactions.craft(actor,captured,custody);
    }
    @Override public dev.aivillages.core.kernel.RecipeTransaction.Mutation depositRecipeOutput(ActorRef actor,ContainerRef destination,
            dev.aivillages.core.kernel.RecipeTransaction.Preflight captured,String custody,int amount) {
        return recipeTransactions.deposit(actor,destination,captured,custody,amount);
    }
    @Override public Movement moveRecipe(ActorRef actor,Cell target,int maximum) {
        return moveSettled(actor,target,maximum,null);
    }
    @Override public Movement moveRecipeInputs(ActorRef actor,Cell target,Cell additional,int maximum) {
        if(!target.dimension().equals(additional.dimension()))return new Movement(false,true,0,0);
        return moveSettled(actor,target,maximum,null,position(additional));
    }
    @Override public Movement movePlacement(ActorRef actor,Cell target,FacilityRef approved,int maximum) {
        if(!approved.dimension().equals(dimension()))return new Movement(false,true,0,0);
        var reserved=new BlockPos(approved.x(),approved.y(),approved.z());
        return position(target).equals(reserved) ? navigate(actor,target,maximum,false,true,null,null,reserved)
                : moveSettled(actor,target,maximum,reserved);
    }
    private Movement moveSettled(ActorRef actor,Cell target,int maximum,BlockPos reserved) {
        return moveSettled(actor,target,maximum,reserved,null);
    }
    private Movement moveSettled(ActorRef actor,Cell target,int maximum,BlockPos reserved,BlockPos additional) {
        Villager v=recipeActor(actor);
        if(v==null)return new Movement(false,true,0,0);
        if(!v.onGround()) {
            recipeSettled.remove(v.getUUID());long travel=sampleTravel(v);
            return travel>1 ? terminal(v,routes.get(v.getUUID()),"invalid-travel",0,travel) : new Movement(false,false,0,travel);
        }
        var result=navigate(actor,target,maximum,false,false,null,null,reserved,additional,reserved==null && additional==null);
        if(!result.reached()) {recipeSettled.remove(v.getUUID());return result;}
        var motion=v.getDeltaMovement();
        if(motion.x*motion.x+motion.z*motion.z>0.0001 || motion.y>0.0001) {
            recipeSettled.remove(v.getUUID());return new Movement(false,false,result.chargedWork(),result.travelBlocks());
        }
        long since=recipeSettled.computeIfAbsent(v.getUUID(),ignored->tick());
        return tick()-since>=2 ? result : new Movement(false,false,result.chargedWork(),result.travelBlocks());
    }
    @Override public boolean onGameThread() { return level.getServer().isSameThread(); }
    @Override public long tick() { return level.getGameTime(); }
    private String dimension() { return level.dimension().identifier().toString(); }
    private Villager villager(ActorRef actor) {
        if (!actor.dimension().equals(dimension())) return null;
        Entity entity = level.getEntity(actor.entityId());
        return entity instanceof Villager v && !v.isRemoved() && v.isAlive() ? v : null;
    }
    private BlockPos position(Cell cell) { return new BlockPos(cell.x(), cell.y(), cell.z()); }
    private boolean loaded(BlockPos pos) {
        return level.hasChunkAt(pos) && level.isPositionEntityTicking(pos)
                && level.getWorldBorder().isWithinBounds(pos);
    }
    boolean loadedForDiscovery(BlockPos pos) { return loaded(pos); }
    boolean discoverable(ActorRef actor, BlockPos pos, Effect effect) {
        Villager v = villager(actor);
        if (v == null || !loaded(v.blockPosition()) || !loaded(pos) || !level.mayInteract(v, pos))
            return false;
        return effect == Effect.OBSERVE || level.getGameRules().get(GameRules.MOB_GRIEFING);
    }
    record ContainerInspection(ObservationStatus status, int wheatCapacity, int slotsInspected,
                               String identity) {
        ContainerInspection {
            if (wheatCapacity < 0 || slotsInspected < 0 || slotsInspected > 128)
                throw new IllegalArgumentException("Container inspection bounds");
        }
    }
    ContainerInspection inspectContainer(ContainerRef destination) {
        BlockPos p = new BlockPos(destination.x(), destination.y(), destination.z());
        if (!destination.dimension().equals(dimension()) || !loaded(p))
            return new ContainerInspection(ObservationStatus.UNKNOWN, 0, 0, "container:" + p.asLong());
        Container container = box(p);
        if (container == null)
            return new ContainerInspection(ObservationStatus.ABSENT, 0, 0, "container:" + p.asLong());
        ItemStack wheat = new ItemStack(Items.WHEAT);
        var measured = WheatContainerCapacity.inspect(container.getContainerSize(), i -> {
            if (!container.canPlaceItem(i,wheat))
                return new WheatContainerCapacity.Slot(false,false,false,0,0);
            ItemStack current = container.getItem(i);
            int limit = current.isEmpty() ? Math.min(wheat.getMaxStackSize(),container.getMaxStackSize(wheat))
                    : Math.min(wheat.getMaxStackSize(),Math.min(current.getMaxStackSize(),container.getMaxStackSize(current)));
            return new WheatContainerCapacity.Slot(true,current.isEmpty(),
                    ItemStack.isSameItemSameComponents(current,wheat),current.getCount(),limit);
        });
        return new ContainerInspection(measured.known() ? ObservationStatus.PRESENT : ObservationStatus.UNKNOWN,
                measured.capacity(),measured.slotsInspected(),container.getClass().getSimpleName() + ":" + p.asLong());
    }
    @Override public ActorState actor(ActorRef actor) {
        Villager v = villager(actor);
        if (v == null) return new ActorState(false, false, actor.dimension(), 0, 0, 0, 0);
        BlockPos p = v.blockPosition();
        observeTravel(v);
        return new ActorState(loaded(p), v.isAlive(), dimension(), p.getX(), p.getY(), p.getZ(),
                v.getInventory().countItem(Items.WHEAT));
    }
    @Override public boolean acquire(ActorRef actor, UUID runId) {
        Villager v = villager(actor);
        if (v == null || !loaded(v.blockPosition()) || !GatewayControl.acquire(v, runId)) return false;
        v.getBrain().stopAll(level, v);
        v.getNavigation().stop();
        ((PathNavigationAccessor)v.getNavigation()).cognitivecraft$setHasDelayedRecomputation(false);
        v.getMoveControl().setWantedPosition(v.getX(), v.getY(), v.getZ(), 0.0);
        BlockPos p=v.blockPosition();
        movementTravel.put(v.getUUID(),new MovementTravel(tick(),p.getX(),p.getY(),p.getZ()));
        return true;
    }
    @Override public boolean holds(ActorRef actor, UUID runId) {
        Villager v = villager(actor);
        return v != null && GatewayControl.holds(v, runId);
    }
    @Override public void release(ActorRef actor, UUID runId) {
        Villager v = villager(actor);
        if (v != null && GatewayControl.holds(v, runId)) {
            recipeTransactions.release(actor);
            terminal(v, routes.get(actor.entityId()), "run-release", 0, 0);
        }
        // An unloaded actor can still have a binding. A late release must never erase
        // the successor's route, charged travel or recipe landing state.
        if (!GatewayControl.releaseByEntity(actor.entityId(), runId)) return;
        movementTravel.remove(actor.entityId());
        routes.remove(actor.entityId());
        recipeSettled.remove(actor.entityId());
    }
    @Override public void brakeMovement(ActorRef actor, UUID runId) {
        Villager v = villager(actor);
        if (v == null || !GatewayControl.holds(v, runId)) return;
        Route route = routes.get(actor.entityId());
        GatewayControl.stopInputs(v, runId);
        if (route == null || !route.runId.equals(runId) || route.brakedAt >= 0) return;
        route.brakedAt = tick();

        // The last paid crossing can be on just one axis of a diagonal.
        // After steering stops, grounded motion decays by the floor and air
        // drag each tick. Limit only the impulse that would coast out of this
        // cell during a pending save. Do this once, never on later pushes.
        if (!v.onGround() || v.isInWater() || v.isInLava() || v.shouldDiscardFriction()) return;
        var floor = v.getBlockPosBelowThatAffectsMyMovement();
        if (!loaded(floor)) return;
        float block = level.getBlockState(floor).getBlock().getFriction();
        float friction = modifiedFriction(block, v.getAttributeValue(Attributes.FRICTION_MODIFIER));
        float drag = modifiedFriction(.91F, v.getAttributeValue(Attributes.AIR_DRAG_MODIFIER));
        double loss = 1.0 - friction * drag;
        var motion = v.getDeltaMovement();
        double x = brakeAxis(v.getX(), motion.x, loss);
        double z = brakeAxis(v.getZ(), motion.z, loss);
        if (x != motion.x || z != motion.z) v.setDeltaMovement(x, motion.y, z);
    }
    // LivingEntity.travelInAir in the pinned server applies both modifiers.
    private static float modifiedFriction(float base, double modifier) {
        return Math.clamp(1F - (1F - base) * (float)modifier, 0F, 1F);
    }
    private static double brakeAxis(double position, double speed, double loss) {
        // The remaining distance of an unpowered stride is speed / loss.
        double edge = Math.floor(position);
        return Math.clamp(speed, (edge - position) * loss, (edge + 1 - position) * loss);
    }
    @Override public long takeObservedTravel(ActorRef actor, UUID runId) {
        if (!holds(actor, runId)) return 0;
        MovementTravel measured = movementTravel.get(actor.entityId());
        return measured == null ? 0 : measured.charge();
    }
    @Override public void stopMovement(ActorRef actor, UUID runId) {
        Villager v = villager(actor);
        if (v == null || !GatewayControl.holds(v, runId)) return;
        terminal(v, routes.get(actor.entityId()), "gateway-stop", 0, 0);
        GatewayControl.stopInputs(v, runId);
        routes.remove(actor.entityId());
        recipeSettled.remove(actor.entityId());
    }
    private void stopOwnedNavigation(Villager v, Route route) {
        if (route != null) GatewayControl.stopInputs(v, route.runId);
    }
    @Override public Reason permit(ValidatedRequest request, Effect effect, Cell target) {
        ActorRef actor = ((ActorValue)request.request().arguments().get("actor")).value();
        Villager v = villager(actor);
        BlockPos pos = position(target);
        if (v == null || !loaded(v.blockPosition())) return Reason.ACTOR_UNAVAILABLE;
        if (!target.dimension().equals(dimension())) return Reason.TARGET_INVALID;
        if (!loaded(pos)) return effect == Effect.OBSERVE ? null : Reason.TARGET_UNAVAILABLE;
        if (!level.mayInteract(v, pos)) return Reason.AUTHORITY_DENIED;
        if ((effect == Effect.HARVEST || effect == Effect.PICKUP || effect == Effect.TRANSFER
                || effect==Effect.WITHDRAW || effect==Effect.CRAFT || effect==Effect.PLACE)
                && !level.getGameRules().get(GameRules.MOB_GRIEFING)) return Reason.AUTHORITY_DENIED;
        if (effectFence.blocked(request, effect, target, GatewayControl.owner(v))) return Reason.INTERRUPTED;
        return null;
    }
    @Override public CropState crop(Cell cell) {
        BlockPos p = position(cell);
        if (!cell.dimension().equals(dimension()) || !loaded(p))
            return new CropState(ObservationStatus.UNKNOWN, false, cell.identity());
        var state = level.getBlockState(p);
        if (!state.is(Blocks.WHEAT))
            return new CropState(ObservationStatus.ABSENT, false, cell.identity());
        return new CropState(ObservationStatus.PRESENT,
                ((CropBlock)Blocks.WHEAT).isMaxAge(state), cell.identity());
    }
    @Override public StockState inventory(ActorRef actor) {
        Villager v = villager(actor);
        if (v == null || !loaded(v.blockPosition()))
            return new StockState(ObservationStatus.UNKNOWN, "actor:" + actor.entityId(), 0, 0);
        return new StockState(ObservationStatus.PRESENT, "actor:" + actor.entityId(),
                v.getInventory().countItem(Items.WHEAT), v.getInventory().countItem(Items.WHEAT_SEEDS));
    }
    @Override public StockState container(ContainerRef destination) {
        BlockPos p = new BlockPos(destination.x(), destination.y(), destination.z());
        if (!destination.dimension().equals(dimension()) || !loaded(p))
            return new StockState(ObservationStatus.UNKNOWN, "container:" + p.asLong(), 0, 0);
        Container box = box(p);
        if (box == null)
            return new StockState(ObservationStatus.ABSENT, "container:" + p.asLong(), 0, 0);
        return new StockState(ObservationStatus.PRESENT, "container:" + p.asLong(),
                box.countItem(Items.WHEAT), box.countItem(Items.WHEAT_SEEDS));
    }
    private Container box(BlockPos p) {
        var e = level.getBlockEntity(p);
        if (!(e instanceof ChestBlockEntity || e instanceof BarrelBlockEntity)) return null;
        if (e instanceof BaseContainerBlockEntity base && base.isLocked()) return null;
        if (e instanceof RandomizableContainerBlockEntity random && random.getLootTable() != null) return null;
        return (Container)e;
    }
    private boolean canReach(Villager v, BlockPos p) {
        return canReach(v, Vec3.atCenterOf(p), p);
    }
    private boolean canReach(Villager v, Vec3 target, BlockPos targetBlock) {
        if (v.distanceToSqr(target) > INTERACTION_REACH * INTERACTION_REACH) return false;
        return clearInteractionRay(v,v.getEyePosition(),target,targetBlock);
    }
    private boolean clearInteractionRay(Villager v,Vec3 eye,Vec3 target,BlockPos targetBlock) {
        var hit = level.clip(new ClipContext(eye, target,
                ClipContext.Block.COLLIDER, ClipContext.Fluid.NONE, v));
        return hit.getType() == HitResult.Type.MISS || hit.getBlockPos().equals(targetBlock);
    }
    private Vec3 oakInteractionPoint(Villager v,BlockPos p) {
        if(!loaded(p) || !loaded(v.blockPosition()))return null;
        for(double height:LOG_INTERACTION_HEIGHTS) {
            var point=new Vec3(p.getX()+.5,p.getY()+height,p.getZ()+.5);
            if(canReach(v,point,p))return point;
        }
        return null;
    }
    private Route newRoute(Villager v,BlockPos target,UUID run,boolean sourceApproach,boolean solidApproach,
                           boolean dropApproach,BlockPos reserved,BlockPos additional) {
        var approaches=additional!=null ? sharedRecipeApproaches(v,target,additional)
                : solidApproach && reserved==null ? logApproaches(v,target) : null;
        return new Route(target,run,sourceApproach,solidApproach,dropApproach,reserved,additional,approaches);
    }
    private List<NavigationRoute.Approach> sharedRecipeApproaches(Villager v,BlockPos target,BlockPos additional) {
        var primary=Vec3.atCenterOf(target);
        var secondary=Vec3.atCenterOf(additional);
        double reachSquared=INTERACTION_REACH*INTERACTION_REACH;
        if(primary.distanceToSqr(secondary)>4*reachSquared)return List.of();
        var candidates=new ArrayList<BlockPos>();
        for(int dx=-2;dx<=2;dx++)for(int dy=-2;dy<=3;dy++)for(int dz=-2;dz<=2;dz++) {
            var foot=target.offset(dx,dy,dz);
            var feet=Vec3.atBottomCenterOf(foot);
            if(feet.distanceToSqr(primary)>reachSquared || feet.distanceToSqr(secondary)>reachSquared
                    || !walkable(v,foot) || !level.noCollision(v,v.getBoundingBox().move(feet.subtract(v.position()))))continue;
            var eye=feet.add(0,v.getEyeY()-v.getY(),0);
            if(clearInteractionRay(v,eye,primary,target) && clearInteractionRay(v,eye,secondary,additional))candidates.add(foot);
        }
        return candidates.stream().sorted(Comparator.comparingDouble((BlockPos foot)->v.distanceToSqr(Vec3.atBottomCenterOf(foot)))
                .thenComparingInt(BlockPos::getX).thenComparingInt(BlockPos::getY).thenComparingInt(BlockPos::getZ))
                .limit(8).map(foot->new NavigationRoute.Approach(foot.getX(),foot.getY(),foot.getZ())).toList();
    }
    private List<NavigationRoute.Approach> logApproaches(Villager v,BlockPos target) {
        var samples=new ArrayList<NavigationRoute.Approach>(8);
        // Standing on another log leaves a held citizen on a block it may need next; use those cells only if nothing else reaches.
        var onLogs=new ArrayList<NavigationRoute.Approach>(8);
        double lowest=java.util.Arrays.stream(LOG_INTERACTION_HEIGHTS).min().orElseThrow();
        double highest=java.util.Arrays.stream(LOG_INTERACTION_HEIGHTS).max().orElseThrow();
        int bottom=(int)Math.ceil(target.getY()+lowest-INTERACTION_REACH);
        int top=(int)Math.floor(target.getY()+highest+INTERACTION_REACH);
        // Interaction targets are blocks; path targets are supported feet cells.
        // Search only the existing reach interval in each adjacent column. Two
        // empty standing/head cells between supports permit at most two samples
        // per column here, preserving NavigationRoute's eight-approach bound.
        for(int dx=-1;dx<=1;dx++)for(int dz=-1;dz<=1;dz++)if(Math.abs(dx)+Math.abs(dz)==1)
            for(int y=bottom;y<=top;y++) {
                var foot=target.offset(dx,y-target.getY(),dz);
                if(!walkable(v,foot))continue;
                var feet=Vec3.atBottomCenterOf(foot);
                if(!level.noCollision(v,v.getBoundingBox().move(feet.subtract(v.position()))))continue;
                boolean inReach=false;
                for(double height:LOG_INTERACTION_HEIGHTS)
                    if(feet.distanceToSqr(new Vec3(target.getX()+.5,target.getY()+height,target.getZ()+.5))
                            <=INTERACTION_REACH*INTERACTION_REACH) {inReach=true;break;}
                if(inReach)(level.getBlockState(foot.below()).is(net.minecraft.tags.BlockTags.LOGS)?onLogs:samples)
                        .add(new NavigationRoute.Approach(foot.getX(),foot.getY(),foot.getZ()));
            }
        return samples.isEmpty()?onLogs:samples;
    }
    static boolean logFooting(BlockPos standing,BlockPos target,double x,double z,boolean faceOnly) {
        long adjacentX=Math.abs((long)standing.getX()-target.getX());
        long adjacentZ=Math.abs((long)standing.getZ()-target.getZ());
        if(adjacentX>1 || adjacentZ>1 || adjacentX+adjacentZ==0 || faceOnly && adjacentX+adjacentZ!=1)return false;
        double dx=x-(target.getX()+.5),dz=z-(target.getZ()+.5);
        return dx*dx+dz*dz<=OAK_APPROACH_DISTANCE_SQUARED;
    }
    @Override public boolean requiresAnotherBlock(ActorRef actor, Cell target) {
        Villager v = villager(actor);
        if (v == null) return false;
        // Horizontal block centres, including the log's vertical ray samples.
        // Ignore Y, obstructions and approach refinements for this lower bound.
        BlockPos feet = v.blockPosition();
        double dx = Math.max(0, Math.abs((long) target.x() - feet.getX()) - .5);
        double dz = Math.max(0, Math.abs((long) target.z() - feet.getZ()) - .5);
        double distance = dx * dx + dz * dz, reach = INTERACTION_REACH * INTERACTION_REACH;
        // A cell includes its lower faces only. A tie at an upper face is outside.
        return distance > reach || distance == reach && (target.x() > feet.getX() || target.z() > feet.getZ());
    }
    @Override public Movement move(ActorRef actor, Cell target, int maxNavigationCalls) {
        return navigate(actor,target,maxNavigationCalls,false);
    }
    @Override public Movement moveToSource(ActorRef actor, Cell target, int maxNavigationCalls) {
        return navigate(actor,target,maxNavigationCalls,true);
    }
    @Override public Movement approachResource(ActorRef actor,Cell target,int maximum,ResourceDelivery.ItemIdentity item) {
        return FabricResourceItems.isLog(item) ? navigate(actor,target,maximum,false,true)
                : SurvivalGateway.WorldAccess.super.approachResource(actor,target,maximum,item);
    }
    @Override public Movement approachResourceDrop(ActorRef actor,UUID id,int expected,int maximum,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item) && !item.equals(ResourceDelivery.WHEAT))
            return SurvivalGateway.WorldAccess.super.approachResourceDrop(actor,id,expected,maximum,item);
        Villager v=villager(actor);Entity entity=level.getEntity(id);
        if(v==null || !(entity instanceof ItemEntity drop) || !drop.isAlive()
                || !(item.equals(ResourceDelivery.WHEAT)?drop.getItem().is(Items.WHEAT) && ItemStack.isSameItemSameComponents(drop.getItem(),new ItemStack(Items.WHEAT)):defaultLog(drop.getItem(),item))
                || drop.getItem().getCount()!=expected)
            return new Movement(false,true,0,0);
        BlockPos actual=drop.blockPosition();
        if(!loaded(actual) || !level.mayInteract(v,actual))return new Movement(false,true,0,0);
        BlockPos standing=level.getBlockState(actual).getCollisionShape(level,actual).isEmpty() ? actual : actual.above();
        return navigate(actor,new Cell(dimension(),standing.getX(),standing.getY(),standing.getZ()),maximum,
                true,false,drop.position(),actual);
    }
    private void observeTravel(Villager v) {
        MovementTravel measured=movementTravel.get(v.getUUID());
        if(measured!=null) {
            BlockPos p=v.blockPosition();measured.observe(tick(),p.getX(),p.getY(),p.getZ(),v.onGround());
        }
    }
    private long sampleTravel(Villager v) {
        observeTravel(v);
        MovementTravel measured=movementTravel.get(v.getUUID());
        return measured==null ? 0 : measured.charge();
    }
    private Movement navigate(ActorRef actor, Cell target, int maxNavigationCalls, boolean sourceApproach) {
        return navigate(actor,target,maxNavigationCalls,sourceApproach,false);
    }
    private Movement navigate(ActorRef actor,Cell target,int maxNavigationCalls,boolean sourceApproach,boolean solidApproach) {
        return navigate(actor,target,maxNavigationCalls,sourceApproach,solidApproach,null,null);
    }
    private Movement navigate(ActorRef actor,Cell target,int maxNavigationCalls,boolean sourceApproach,boolean solidApproach,
                              Vec3 interactionPoint,BlockPos interactionBlock) {
        return navigate(actor,target,maxNavigationCalls,sourceApproach,solidApproach,interactionPoint,interactionBlock,null);
    }
    private Movement navigate(ActorRef actor,Cell target,int maxNavigationCalls,boolean sourceApproach,boolean solidApproach,
                              Vec3 interactionPoint,BlockPos interactionBlock,BlockPos reserved) {
        return navigate(actor,target,maxNavigationCalls,sourceApproach,solidApproach,interactionPoint,interactionBlock,reserved,null);
    }
    private Movement navigate(ActorRef actor,Cell target,int maxNavigationCalls,boolean sourceApproach,boolean solidApproach,
                              Vec3 interactionPoint,BlockPos interactionBlock,BlockPos reserved,BlockPos additional) {
        return navigate(actor,target,maxNavigationCalls,sourceApproach,solidApproach,interactionPoint,interactionBlock,reserved,additional,false);
    }
    private Movement navigate(ActorRef actor,Cell target,int maxNavigationCalls,boolean sourceApproach,boolean solidApproach,
                              Vec3 interactionPoint,BlockPos interactionBlock,BlockPos reserved,BlockPos additional,boolean settleRecipe) {
        Villager v = villager(actor);
        if (v == null) {
            routes.remove(actor.entityId());
            return new Movement(false, true, 0, 0);
        }
        BlockPos targetPos = position(target), now = v.blockPosition();
        boolean ownedDrop=interactionPoint!=null,oakApproach=solidApproach || ownedDrop;
        Vec3 point=ownedDrop ? interactionPoint : Vec3.atCenterOf(targetPos);
        if(solidApproach && reserved==null) {
            var visible=oakInteractionPoint(v,targetPos);
            if(visible!=null)point=visible;
        }
        BlockPos rayTarget=ownedDrop ? interactionBlock : targetPos;
        long travel=sampleTravel(v);
        if (travel > 1) return terminal(v, routes.get(v.getUUID()), "invalid-travel", 0, travel);
        v.getLookControl().setLookAt(point.x,point.y,point.z);
        // Placement must use the exact center ray required by placeTable. Oak's
        // alternate harvest points and tighter radius are not placement reach.
        boolean adjacent=reserved!=null && solidApproach
                ? Math.abs((long)now.getX()-targetPos.getX())+Math.abs((long)now.getZ()-targetPos.getZ())==1
                : logFooting(now,targetPos,v.getX(),v.getZ(),true);
        // A worker can still be falling or jumping when a request starts. Wait
        // for ordinary landing before spending finite ground-path approaches.
        Route route = routes.get(v.getUUID());
        if (!v.onGround()) {
            if(route!=null)route.settledSince=-1;
            return new Movement(false,false,0,travel);
        }
        if(oakApproach && route==null) {
            UUID owner=GatewayControl.owner(v);
            if(owner==null)return new Movement(false,true,0,travel);
            route=newRoute(v,targetPos,owner,sourceApproach,solidApproach,ownedDrop,reserved,additional);routes.put(v.getUUID(),route);
        }
        boolean selectedFace = route == null || route.approachTarget == null
                || now.getX() == route.approachTarget.getX() && now.getZ() == route.approachTarget.getZ()
                && Math.abs(v.getY()-route.approachTarget.getY())<=0.125;
        // A routed recipe worker should finish its declared standing approach.
        // Crossing the interaction radius while walking is not stable custody reach.
        boolean recipeApproach = !settleRecipe || route==null || route.approachTarget==null || now.equals(route.approachTarget);
        boolean clearStanding=reserved==null || !v.getBoundingBox().intersects(new AABB(reserved));
        boolean sharedReach=additional==null || loaded(additional) && recipeReach(v,additional);
        if (recipeApproach && clearStanding && sharedReach && (!solidApproach || adjacent && v.onGround() && selectedFace) && canReach(v,point,rayTarget) && (!sourceApproach
                || v.distanceToSqr(point) <= (ownedDrop ? OAK_DROP_APPROACH_DISTANCE_SQUARED : SOURCE_APPROACH_DISTANCE_SQUARED))) {
            if (oakApproach) {
                stopOwnedNavigation(v, route);
                var motion = v.getDeltaMovement();
                if (motion.x * motion.x + motion.z * motion.z > OAK_SETTLED_MOTION_SQUARED || motion.y>0.0001) {
                    route.settledSince=-1;
                    return new Movement(false,false,0,travel);
                }
                if(route.settledSince<0 || !now.equals(route.settledCell)) {
                    route.settledSince=tick();route.settledCell=now;
                }
                if(tick()-route.settledSince<2)return new Movement(false,false,0,travel);
            }
            return terminal(v, routes.get(v.getUUID()), "physical-reach-and-los", 0, travel);
        }
        if (maxNavigationCalls < 1) {
            // The last crossing can precede the end of a stride. On the braking
            // tick only, allow inertial movement toward the target in this cell.
            // No path, refinement or interaction until actual reach is observed.
            if (route != null && route.brakedAt == tick() && route.target.equals(targetPos)
                    && GatewayControl.holds(v, route.runId) && v.getNavigation().isDone()) {
                var motion = v.getDeltaMovement();
                var coast = v.position().add(motion.x, 0, motion.z);
                if (BlockPos.containing(coast).equals(now) && coast.distanceToSqr(point) < v.distanceToSqr(point))
                    return new Movement(false, false, 0, travel);
            }
            return terminal(v, route, "navigation-work-exhausted", 0, travel);
        }
        if(route!=null)route.settledSince=-1;
        if (!loaded(targetPos) || !level.mayInteract(v, targetPos)
                || additional!=null && (!loaded(additional) || !level.mayInteract(v,additional)))
            return terminal(v, routes.get(v.getUUID()), "target-unavailable", 0, travel);
        if (route != null && (!route.target.equals(targetPos) || route.sourceApproach != sourceApproach
                || route.solidApproach != solidApproach || route.dropApproach != ownedDrop
                || !Objects.equals(route.reserved,reserved) || !Objects.equals(route.additional,additional))) {
            stopOwnedNavigation(v, route);
            routes.remove(v.getUUID());
            route = null;
        }
        if (route == null) {
            UUID runId = GatewayControl.owner(v);
            if (runId == null) return new Movement(false, true, 0, travel);
            route = newRoute(v,targetPos,runId,sourceApproach,solidApproach,ownedDrop,reserved,additional);
            routes.put(v.getUUID(),route);
        }
        if (route.policy.stage() == NavigationRoute.Stage.FOLLOW_PATH) {
            Path active = v.getNavigation().getPath();
            NavigationRoute.PathSample sample = active == null ? null : sample(active, v);
            var endpoint = settledEndpoint(v,route,active,settleRecipe);
            if (route.policy.follow(sample, tick(),endpoint) == NavigationRoute.Follow.CONTINUE) {
                if(endpoint!=null)refineEndpoint(v,route,endpoint);
                return new Movement(false, false, 0, travel);
            }
            stopOwnedNavigation(v, route);
            // A replaced path, exhausted cursor or stalled waypoint consumes the
            // approach. The next poll may submit at most one new path.
            return route.policy.hasRemaining() ? new Movement(false, false, 0, travel)
                    : terminal(v, route, "approaches-exhausted", 0, travel);
        }
        NavigationRoute.Approach approach;
        while ((approach = route.policy.select(new NavigationRoute.Position(
                v.getX(), v.getY(), v.getZ()))) != null) {
            BlockPos candidate = new BlockPos(approach.x(), approach.y(), approach.z());
            if (!walkable(v, candidate)) {
                route.policy.abandon("invalid-approach");
                continue;
            }
            // Planner tolerance zero is not a promise that the villager occupies
            // this cell or can interact. Inspect the resulting live path and reach.
            route.policy.chargedPathfinding();
            Path proposed = v.getNavigation().createPath(candidate, 0);
            boolean plannerReached = proposed != null && proposed.canReach();
            boolean validGeometry = plannerReached && permittedPath(v, proposed);
            boolean accepted = validGeometry && v.getNavigation().moveTo(proposed, 0.65);
            route.policy.note("createPath=" + (proposed != null) + " canReach=" + plannerReached
                    + " geometry=" + validGeometry + " moveTo=" + accepted
                    + " plannerTarget=" + (proposed == null ? "none" : proposed.getTarget())
                    + " end=" + (proposed == null ? "none" : proposed.getEndNode()));
            if (proposed == null) route.policy.abandon("null-path");
            else if (!plannerReached) route.policy.abandon("partial-path");
            else if (!validGeometry) route.policy.abandon("invalid-path-geometry");
            else if (!accepted) route.policy.abandon("moveTo-rejected");
            else {
                Path active = v.getNavigation().getPath();
                NavigationRoute.PathSample initial = active == null ? null : sample(active, v);
                if (initial == null) route.policy.abandon("no-active-path");
                else {
                    route.approachTarget = candidate;
                    var endpoint=settledEndpoint(v,route,active,settleRecipe);
                    route.policy.accepted(initial, tick(),endpoint);
                    if (initial.node() >= initial.count() && endpoint==null) {
                        route.policy.abandon("finished-outside-reach");
                        stopOwnedNavigation(v, route);
                    } else if(endpoint!=null)refineEndpoint(v,route,endpoint);
                }
            }
            if (route.policy.stage() == NavigationRoute.Stage.SELECT_APPROACH)
                stopOwnedNavigation(v, route);
            return route.policy.hasRemaining() || route.policy.stage() == NavigationRoute.Stage.FOLLOW_PATH
                    ? new Movement(false, false, 1, travel)
                    : terminal(v, route, "approaches-exhausted", 1, travel);
        }
        return terminal(v, route, "approaches-exhausted", 0, travel);
    }
    private NavigationRoute.Position settledEndpoint(Villager v,Route route,Path path,boolean settleRecipe) {
        BlockPos goal=route.approachTarget;
        if(!(settleRecipe || route.solidApproach || route.dropApproach || route.reserved!=null || route.additional!=null) || goal==null || path==null || !path.isDone()
                || path.getEndNode()==null || !GatewayControl.holds(v,route.runId)
                || !v.onGround() || Math.abs(v.getY()-goal.getY())>0.125 || !walkable(v,goal))return null;
        var end=path.getEndNode();
        if(end.x!=goal.getX() || end.y!=goal.getY() || end.z!=goal.getZ())return null;
        // Refine only toward the exact point declared by this finite approach.
        // NavigationRoute still rejects any undeclared or distant endpoint.
        var approach=route.policy.approach();if(approach==null)return null;
        var feet=approach.feet();var point=new Vec3(feet.x(),feet.y(),feet.z());
        if(v.distanceToSqr(point)>1.0 || !canReach(v,point,goal))return null;
        return new NavigationRoute.Position(point.x,point.y,point.z);
    }
    private void refineEndpoint(Villager v,Route route,NavigationRoute.Position endpoint) {
        // The native path ended within its normal tolerance, outside the exact
        // interaction position. Ordinary collision-aware movement closes this last step;
        // the same policy still checks real path identity, progress and stall time.
        route.endpointRefined=true;
        v.getMoveControl().setWantedPosition(endpoint.x(),endpoint.y(),endpoint.z(),0.65);
    }
    private boolean permittedPath(Villager v, Path path) {
        if (path.getNodeCount() < 1 || path.getNodeCount() > MAX_PATH_NODES
                || path.getEndNode() == null || path.getTarget() == null) return false;
        var end = path.getEndNode();
        BlockPos endPos = new BlockPos(end.x, end.y, end.z);
        return loaded(endPos) && loaded(endPos.above()) && level.mayInteract(v, endPos)
                && loaded(path.getTarget()) && level.mayInteract(v, path.getTarget());
    }
    private NavigationRoute.PathSample sample(Path path, Villager v) {
        if (!permittedPath(v, path)) return null;
        long geometry = 0xcbf29ce484222325L;
        geometry = (geometry ^ path.getTarget().asLong()) * 0x100000001b3L;
        for (int i = 0; i < path.getNodeCount(); i++) {
            var node = path.getNode(i);
            geometry = (geometry ^ new BlockPos(node.x, node.y, node.z).asLong()) * 0x100000001b3L;
        }
        int index = path.getNextNodeIndex();
        if (index < 0 || index > path.getNodeCount()) return null;
        Vec3 waypoint = index == path.getNodeCount() ? v.position()
                : path.getNextEntityPos(v);
        return new NavigationRoute.PathSample(path, geometry, index, path.getNodeCount(),
                new NavigationRoute.Position(waypoint.x, waypoint.y, waypoint.z),
                new NavigationRoute.Position(v.getX(), v.getY(), v.getZ()));
    }
    private Movement terminal(Villager v, Route route, String reason, int work, long travel) {
        MovementTravel measured=movementTravel.get(v.getUUID());
        if(reason.equals("physical-reach-and-los") && measured!=null && !measured.drained()) {
            stopOwnedNavigation(v,route);
            return new Movement(false,false,work,travel);
        }
        if (route != null) {
            route.policy.terminal(reason);
            stopOwnedNavigation(v, route);
            lastNavigationSummary = new NavigationSummary(v.getUUID(), route.policy.attempts(),
                    route.policy.navigationCalls(), reason, route.endpointRefined);
            if (Boolean.getBoolean("cognitivecraft.gametest.trace")
                    || Boolean.getBoolean("cognitivecraft.navigation.trace")) {
                var sample = route.policy.lastSample();
                System.out.println("CognitiveCraft MOVE route actor=" + v.getUUID()
                        + " position=" + v.position() + " target=" + route.target
                        + " targetDistance=" + v.distanceToSqr(Vec3.atCenterOf(route.target))
                        + " lineOfSight=" + canReach(v, route.target)
                        + " approach=" + route.policy.approach() + " selectedApproach=" + route.approachTarget + " generation="
                        + route.policy.generation() + " node=" + (sample == null ? "none"
                        : sample.node() + "/" + sample.count()) + " waypoint="
                        + (sample == null ? "none" : sample.waypoint()) + " waypointDistance="
                        + (sample == null ? "none" : sample.distance()) + " lastCredited="
                        + route.policy.bestDistance() + " lastProgressTick="
                        + route.policy.lastProgress() + " attemptStartTick="
                        + route.policy.attemptStart() + " attempts=" + route.policy.attempts()
                        + " navigationCalls=" + route.policy.navigationCalls()
                        + " reason=" + reason + " history=" + route.policy.history());
            }
            routes.remove(v.getUUID());
        }
        return new Movement(reason.equals("physical-reach-and-los"),
                !reason.equals("physical-reach-and-los"), work, travel);
    }
    private boolean walkable(Villager v, BlockPos foot) {
        if (!loaded(foot) || !loaded(foot.above()) || !loaded(foot.below())
                || !level.mayInteract(v, foot)) return false;
        return level.getBlockState(foot).getCollisionShape(level,foot).isEmpty()
                && level.getBlockState(foot.above()).getCollisionShape(level,foot.above()).isEmpty()
                && !level.getBlockState(foot.below()).getCollisionShape(level,foot.below()).isEmpty();
    }
    private static boolean defaultLog(ItemStack stack,ResourceDelivery.ItemIdentity item) {
        return !stack.isEmpty() && ItemStack.isSameItemSameComponents(stack,new ItemStack(FabricResourceItems.item(item)));
    }
    private static boolean defaultOak(ItemStack stack) {
        return !stack.isEmpty() && ItemStack.isSameItemSameComponents(stack,new ItemStack(Items.OAK_LOG));
    }
    private Container oakBox(BlockPos p) {
        var state=level.getBlockState(p);
        if (state.is(Blocks.CHEST) && state.getValue(ChestBlock.TYPE)!=ChestType.SINGLE) return null;
        Container container=box(p);
        return container!=null && container.getContainerSize()<=128 ? container : null;
    }
    record ItemContainerInspection(ObservationStatus status,int capacity,int slotsInspected,String identity) { }
    ItemContainerInspection inspectOakContainer(ContainerRef target) {return inspectLogContainer(target,ResourceDelivery.OAK_LOG);}
    ItemContainerInspection inspectLogContainer(ContainerRef target,ResourceDelivery.ItemIdentity item) {
        BlockPos p=new BlockPos(target.x(),target.y(),target.z());
        if (!target.dimension().equals(dimension()) || !loaded(p))
            return new ItemContainerInspection(ObservationStatus.UNKNOWN,0,0,"unavailable");
        Container c=oakBox(p);
        if(c==null) return new ItemContainerInspection(ObservationStatus.ABSENT,0,0,"unsuitable");
        var sample=itemCapacity(c,new ItemStack(FabricResourceItems.item(item)));
        return new ItemContainerInspection(sample.known() ? ObservationStatus.PRESENT : ObservationStatus.UNKNOWN,
                sample.capacity(),sample.slotsInspected(),"container:"+p.asLong());
    }
    ItemContainerInspection inspectPlankContainer(ContainerRef target) {return inspectRecipeContainer(target,ResourceDelivery.OAK_PLANKS);}
    ItemContainerInspection inspectRecipeContainer(ContainerRef target,ResourceDelivery.ItemIdentity item) {
        BlockPos p=new BlockPos(target.x(),target.y(),target.z());
        if(!target.dimension().equals(dimension()) || !loaded(p))return new ItemContainerInspection(ObservationStatus.UNKNOWN,0,0,"unavailable");
        Container c=oakBox(p);if(c==null)return new ItemContainerInspection(ObservationStatus.ABSENT,0,0,"unsuitable");
        var sample=itemCapacity(c,new ItemStack(FabricResourceItems.item(item)));
        return new ItemContainerInspection(sample.known() ? ObservationStatus.PRESENT : ObservationStatus.UNKNOWN,sample.capacity(),sample.slotsInspected(),
                "plank-container:"+p.asLong()+":"+System.identityHashCode(c));
    }
    private static ItemContainerCapacity.Sample itemCapacity(Container c,ItemStack item) {
        int itemLimit=Math.min(item.getMaxStackSize(),c.getMaxStackSize(item));
        return ItemContainerCapacity.inspect(c.getContainerSize(),slot -> {
            ItemStack current=c.getItem(slot);
            int limit=current.isEmpty()?itemLimit:Math.min(itemLimit,current.getMaxStackSize());
            return new ItemContainerCapacity.Slot(c.canPlaceItem(slot,item),current.isEmpty(),
                    ItemStack.isSameItemSameComponents(current,item),current.getCount(),limit);
        });
    }
    private static String logInventoryFingerprint(StringBuilder rows) {
        try { return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                .digest(rows.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8))); }
        catch(java.security.NoSuchAlgorithmException impossible) { throw new AssertionError(impossible); }
    }
    /** A single shared notice per loaded chunk. A change is only a reason to observe again. */
    List<BooleanSupplier> onSourceMutation(Cuboid area) {
        var notices = new ArrayList<BooleanSupplier>();
        if (!area.dimension().equals(dimension())) return notices;
        for (int x=area.minX()>>4; x<=area.maxX()>>4; x++)
            for (int z=area.minZ()>>4; z<=area.maxZ()>>4; z++) {
                var chunk=level.getChunkSource().getChunkNow(x,z);
                if (chunk instanceof dev.aivillages.fabric.runtime.evidence.HarvestSourceParticipant participant)
                    notices.add(participant.cognitivecraft$harvestSources().onNextMutation());
            }
        return notices;
    }
    @Override public ItemBlock resourceBlock(Cell target,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceBlock(target,item);
        BlockPos p=position(target);
        if(!target.dimension().equals(dimension()) || !loaded(p))
            return new ItemBlock(ObservationStatus.UNKNOWN,false,target.identity(),0);
        var state=level.getBlockState(p);
        if(!state.is(FabricResourceItems.log(item))) return new ItemBlock(ObservationStatus.ABSENT,false,target.identity(),0);
        float hardness=state.getDestroySpeed(level,p);
        long ticks=(long)Math.ceil((double)hardness*30.0);
        boolean supported=Float.isFinite(hardness) && hardness>0 && !state.requiresCorrectToolForDrops()
                && ticks>=1 && ticks<=200;
        return new ItemBlock(ObservationStatus.PRESENT,supported,
                dev.aivillages.fabric.runtime.evidence.HarvestSourceState.blockStateText(state),supported ? (int)ticks : 0);
    }
    @Override public ItemStock resourceInventory(ActorRef actor,ResourceDelivery.ItemIdentity item) {
        if(item.equals(ResourceDelivery.BIRCH_PLANKS) || item.equals(ResourceDelivery.OAK_PLANKS) || item.equals(ResourceDelivery.STICK) || item.equals(ResourceDelivery.WOODEN_AXE) || item.equals(ResourceDelivery.CRAFTING_TABLE)) {
            var v=recipeActor(actor);if(v==null)return new ItemStock(ObservationStatus.UNKNOWN,"unavailable",0,0,"",null);
            return recipeStock(v.getInventory(),"actor:"+actor.entityId(),item);
        }
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceInventory(actor,item);
        Villager v=villager(actor);
        if(v==null || !loaded(v.blockPosition()))
            return new ItemStock(ObservationStatus.UNKNOWN,"actor:"+actor.entityId(),0,0,"",null);
        Container c=v.getInventory(); long quantity=0; Reason reason=null;
        int size=c.getContainerSize();
        if(size>128) return new ItemStock(ObservationStatus.UNKNOWN,"actor:"+actor.entityId(),0,0,"",Reason.BUDGET_EXHAUSTED);
        var nativeItem=FabricResourceItems.item(item);
        var prototype=new ItemStack(nativeItem);
        String log=item.equals(ResourceDelivery.OAK_LOG)?"oak":item.equals(ResourceDelivery.BIRCH_LOG)?"birch":item.id();
        String unsupported="unsupported-"+log;
        // Bind the amount and its exact slot/count fingerprint to the same inventory read.
        var rows=new StringBuilder();
        for(int slot=0;slot<size;slot++) {
            ItemStack stack=c.getItem(slot);
            String kind="other";
            if(stack.isEmpty())kind="empty";
            else if(ItemStack.isSameItemSameComponents(stack,prototype)) {
                kind=log;quantity=Math.addExact(quantity,stack.getCount());
            }else if(stack.is(nativeItem)) {
                kind=unsupported;reason=Reason.TARGET_INVALID;
            }
            rows.append(slot).append(':').append(kind).append(':').append(stack.getCount()).append(';');
        }
        var capacity=itemCapacity(c,prototype);
        return new ItemStock(ObservationStatus.PRESENT,"actor:"+actor.entityId(),quantity,capacity.capacity(),
                logInventoryFingerprint(rows),reason);
    }
    @Override public ItemStock resourceContainer(ContainerRef target,ResourceDelivery.ItemIdentity item) {
        if(item.equals(ResourceDelivery.BIRCH_PLANKS) || item.equals(ResourceDelivery.OAK_PLANKS) || item.equals(ResourceDelivery.STICK) || item.equals(ResourceDelivery.WOODEN_AXE) || item.equals(ResourceDelivery.CRAFTING_TABLE)) {
            Container c=recipeContainer(target);if(c==null)return new ItemStock(ObservationStatus.UNKNOWN,"unavailable",0,0,"",null);
            return recipeStock(c,"container:"+new BlockPos(target.x(),target.y(),target.z()).asLong(),item);
        }
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceContainer(target,item);
        var inspection=inspectLogContainer(target,item);
        long quantity=0;
        if(inspection.status()==ObservationStatus.PRESENT) {
            Container c=oakBox(new BlockPos(target.x(),target.y(),target.z()));
            for(int slot=0;slot<c.getContainerSize();slot++) if(defaultLog(c.getItem(slot),item))
                quantity=Math.addExact(quantity,c.getItem(slot).getCount());
        }
        return new ItemStock(inspection.status(),inspection.identity(),quantity,inspection.capacity(),"",null);
    }
    @Override public boolean resourceContainerAvailable(ContainerRef target,ResourceDelivery.ItemIdentity item) {
        if(!item.equals(ResourceDelivery.WHEAT))return SurvivalGateway.WorldAccess.super.resourceContainerAvailable(target,item);
        var pos=new BlockPos(target.x(),target.y(),target.z());
        return target.dimension().equals(dimension()) && loaded(pos) && box(pos)!=null;
    }
    @Override public Reason resourceBreakEligibility(ActorRef actor,Cell target,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceBreakEligibility(actor,target,item);
        Villager v=villager(actor); BlockPos p=position(target);
        if(v==null || !target.dimension().equals(dimension()) || !loaded(p)) return Reason.TARGET_UNAVAILABLE;
        if(!level.mayInteract(v,p) || !level.getGameRules().get(GameRules.MOB_GRIEFING)
                || !level.getGameRules().get(GameRules.BLOCK_DROPS)) return Reason.AUTHORITY_DENIED;
        if(!v.getMainHandItem().isEmpty() || !v.getOffhandItem().isEmpty() || !v.getActiveEffects().isEmpty())
            return Reason.TARGET_INVALID;
        // Navigation selects a face. The actual break can continue from a nearby
        // corner while the same physical distance and line of sight still hold.
        boolean footing=logFooting(v.blockPosition(),p,v.getX(),v.getZ(),false);
        if(!v.onGround() || v.isInWater() || v.isInLava() || !footing || oakInteractionPoint(v,p)==null) {
            if(Boolean.getBoolean("cognitivecraft.navigation.trace"))
                System.out.println("CognitiveCraft LOG_BREAK unavailable actor="+v.getUUID()+" position="+v.position()
                        +" target="+p+" onGround="+v.onGround()+" water="+v.isInWater()+" lava="+v.isInLava()
                        +" footing="+footing+" tick="+tick());
            return Reason.TARGET_UNAVAILABLE;
        }
        return resourceBlock(target,item).eligible() ? null : Reason.TARGET_INVALID;
    }
    @Override public ItemHarvest resourceHarvest(ActorRef actor,Cell target,ResourceDelivery.ItemIdentity item,long elapsedTicks) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceHarvest(actor,target,item,elapsedTicks);
        Reason reason=resourceBreakEligibility(actor,target,item);
        if(reason!=null) return new ItemHarvest(false,List.of(),reason);
        ItemBlock witness=resourceBlock(target,item);
        if(elapsedTicks<witness.breakTicks()) return new ItemHarvest(false,List.of(),Reason.TARGET_UNAVAILABLE);
        Villager v=villager(actor); BlockPos p=position(target); var state=level.getBlockState(p);
        List<ItemStack> loot=Block.getDrops(state,level,p,null,v,ItemStack.EMPTY);
        long oakUnits=0;
        for(ItemStack stack:loot) if(stack.is(FabricResourceItems.item(item)) && !stack.isEmpty()) oakUnits=Math.addExact(oakUnits,stack.getCount());
        if(loot.size()>64 || oakUnits>64 || loot.stream().anyMatch(s -> s.is(FabricResourceItems.item(item))
                && (!defaultLog(s,item) || s.getCount()>s.getMaxStackSize())))
            return new ItemHarvest(false,List.of(),Reason.TARGET_INVALID);
        ItemStock capacity=resourceInventory(actor,item);
        if(capacity.status()!=ObservationStatus.PRESENT || capacity.reason()!=null || capacity.capacity()<oakUnits)
            return new ItemHarvest(false,List.of(),capacity.reason()==null ? Reason.TARGET_UNAVAILABLE : capacity.reason());
        if(!level.setBlock(p,Blocks.AIR.defaultBlockState(),3)) return new ItemHarvest(false,List.of(),Reason.ACTION_FAILED);
        List<ItemDrop> tracked=new ArrayList<>(); boolean failed=false;
        for(ItemStack stack:loot) {
            if(stack.isEmpty()) continue;
            ItemEntity entity=new ItemEntity(level,p.getX()+.5,p.getY()+.25,p.getZ()+.5,stack.copy());
            entity.setDefaultPickUpDelay(); entity.setThrower(v);
            // Vanilla merge equality includes target. A unique target prevents both foreign
            // stock and other batches merging into this entity; manual gateway pickup keeps
            // the exact stack. The tick mixin clears the target when actor control is lost.
            if(defaultLog(stack,item)) entity.setTarget(entity.getUUID());
            dev.aivillages.fabric.runtime.evidence.HarvestBirthScope.spawned(entity);
            if(!level.addFreshEntity(entity)) { failed=true; continue; }
            if(defaultLog(stack,item)) tracked.add(new ItemDrop(entity.getUUID(),stack.getCount()));
        }
        return new ItemHarvest(true,tracked,failed ? Reason.ACTION_FAILED : null);
    }
    @Override public ItemDropState resourceDrop(UUID id,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceDrop(id,item);
        Entity entity=level.getEntity(id);
        if(!(entity instanceof ItemEntity drop) || drop.isRemoved())
            return new ItemDropState(ObservationStatus.ABSENT,new Cell(dimension(),0,0,0),0);
        BlockPos p=drop.blockPosition();
        return new ItemDropState(loaded(p) ? ObservationStatus.PRESENT : ObservationStatus.UNKNOWN,
                new Cell(dimension(),p.getX(),p.getY(),p.getZ()),defaultLog(drop.getItem(),item) ? drop.getItem().getCount() : 0);
    }
    @Override public boolean resourcePickupDelayed(ActorRef actor,UUID id,int expected,ResourceDelivery.ItemIdentity item) {
        var v=villager(actor);var entity=level.getEntity(id);
        if(v==null || !(entity instanceof ItemEntity drop) || !drop.isAlive() || !loaded(drop.blockPosition()) || drop.getItem().getCount()!=expected)return false;
        boolean matching=item.equals(ResourceDelivery.WHEAT)?drop.getItem().is(Items.WHEAT):FabricResourceItems.isLog(item)&&defaultLog(drop.getItem(),item);
        return matching && drop.hasPickUpDelay();
    }
    @Override public ItemPickup resourcePickup(ActorRef actor,UUID id,int expected,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourcePickup(actor,id,expected,item);
        Villager v=villager(actor); Entity entity=level.getEntity(id);
        if(v==null || !(entity instanceof ItemEntity drop) || !drop.isAlive() || !loaded(drop.blockPosition()))
            return pickupRejected(actor,entity,expected,Reason.STALE_OBSERVATION,"actor-or-entity-unavailable");
        if(!level.mayInteract(v,drop.blockPosition()) || !level.getGameRules().get(GameRules.MOB_GRIEFING))
            return pickupRejected(actor,drop,expected,Reason.AUTHORITY_DENIED,"current-authority");
        ItemStack stack=drop.getItem();
        if(!defaultLog(stack,item) || stack.getCount()!=expected)
            return pickupRejected(actor,drop,expected,Reason.STALE_OBSERVATION,"identity-or-quantity");
        if(drop.hasPickUpDelay())
            return pickupRejected(actor,drop,expected,Reason.TARGET_UNAVAILABLE,"native-pickup-delay");
        if(!canReach(v,drop.position(),drop.blockPosition()))
            return pickupRejected(actor,drop,expected,Reason.TARGET_UNAVAILABLE,"native-distance-or-ray");
        ItemStack remaining=v.getInventory().addItem(stack.copy()); int moved=stack.getCount()-remaining.getCount();
        if(moved<=0) return pickupRejected(actor,drop,expected,Reason.TARGET_UNAVAILABLE,"native-inventory-capacity");
        if(remaining.isEmpty()) drop.discard(); else drop.setItem(remaining);
        v.getInventory().setChanged(); return new ItemPickup(moved,remaining.getCount(),null);
    }
    private ItemPickup pickupRejected(ActorRef actor,Entity entity,int expected,Reason reason,String guard) {
        if(Boolean.getBoolean("cognitivecraft.gametest.trace") || Boolean.getBoolean("cognitivecraft.navigation.trace")) {
            var v=villager(actor);
            boolean inspectRay=v!=null && entity!=null && loaded(v.blockPosition()) && loaded(entity.blockPosition())
                    && level.mayInteract(v,entity.blockPosition())
                    && v.distanceToSqr(entity.position())<=INTERACTION_REACH*INTERACTION_REACH;
            var hit=!inspectRay ? null : level.clip(new ClipContext(v.getEyePosition(),entity.position(),
                    ClipContext.Block.COLLIDER,ClipContext.Fluid.NONE,v));
            System.out.println("CognitiveCraft LOG_PICKUP rejected guard="+guard+" reason="+reason
                    +" run="+(v==null ? null : GatewayControl.owner(v))+" actor="+actor.entityId()
                    +" actorPosition="+(v==null ? null : v.position())+" expected="+expected
                    +" drop="+(entity==null ? null : entity.getUUID())+" alive="+(entity!=null && entity.isAlive())
                    +" position="+(entity==null ? null : entity.position())+" cell="+(entity==null ? null : entity.blockPosition())
                    +" distanceSquared="+(v==null || entity==null ? null : v.distanceToSqr(entity.position()))
                    +" hitType="+(hit==null ? null : hit.getType())+" hitBlock="+(hit==null ? null : hit.getBlockPos())
                    +" stack="+(entity instanceof ItemEntity d ? d.getItem() : null)+" tick="+tick());
        }
        return new ItemPickup(0,expected,reason);
    }
    @Override public ItemTransfer resourceTransferOne(ActorRef actor,ContainerRef target,ResourceDelivery.ItemIdentity item) {
        if(!FabricResourceItems.isLog(item)) return SurvivalGateway.WorldAccess.super.resourceTransferOne(actor,target,item);
        Villager v=villager(actor); BlockPos p=new BlockPos(target.x(),target.y(),target.z());
        if(v==null || !target.dimension().equals(dimension()) || !loaded(p) || !canReach(v,p))
            return new ItemTransfer(0,Reason.TARGET_UNAVAILABLE);
        if(!level.mayInteract(v,p) || !level.getGameRules().get(GameRules.MOB_GRIEFING))
            return new ItemTransfer(0,Reason.AUTHORITY_DENIED);
        Container c=oakBox(p); if(c==null) return new ItemTransfer(0,Reason.TARGET_INVALID);
        var inventory=v.getInventory(); int from=-1,to=-1;
        for(int i=0;i<inventory.getContainerSize();i++) if(defaultLog(inventory.getItem(i),item)) { from=i; break; }
        if(from<0) return new ItemTransfer(0,Reason.RESOURCE_MISSING);
        ItemStack one=inventory.getItem(from).copyWithCount(1);
        for(int i=0;i<c.getContainerSize();i++) {
            ItemStack current=c.getItem(i);
            int limit=Math.min(one.getMaxStackSize(),c.getMaxStackSize(one));
            if(!current.isEmpty()) limit=Math.min(limit,current.getMaxStackSize());
            if(c.canPlaceItem(i,one) && (current.isEmpty() && limit>=1
                    || ItemStack.isSameItemSameComponents(current,one) && current.getCount()<limit)) { to=i; break; }
        }
        if(to<0) return new ItemTransfer(0,Reason.TARGET_UNAVAILABLE);
        inventory.removeItem(from,1);
        if(c.getItem(to).isEmpty()) c.setItem(to,one); else c.getItem(to).grow(1);
        inventory.setChanged(); c.setChanged(); return new ItemTransfer(1,null);
    }
    private ItemStock recipeStock(Container c,String identity,ResourceDelivery.ItemIdentity item) {
        var nativeItem=FabricResourceItems.item(item);
        long quantity=0;Reason invalid=null;
        for(int i=0;i<c.getContainerSize();i++) {
            ItemStack s=c.getItem(i);
            if(FabricRecipeTransactions.plain(s,nativeItem))quantity=Math.addExact(quantity,s.getCount());
            else if(s.is(nativeItem))invalid=Reason.TARGET_INVALID;
        }
        var capacity=itemCapacity(c,new ItemStack(nativeItem));
        return new ItemStock(ObservationStatus.PRESENT,identity,quantity,capacity.capacity(),FabricRecipeTransactions.fingerprint(c),invalid);
    }
    @Override public Harvest harvest(ActorRef actor, Cell target) {
        Villager v = villager(actor);
        BlockPos p = position(target);
        if (v == null || !loaded(p) || !level.mayInteract(v, p)
                || !level.getGameRules().get(GameRules.MOB_GRIEFING))
            return new Harvest(false, List.of(), Reason.AUTHORITY_DENIED);
        if (!canReach(v, p)) return new Harvest(false, List.of(), Reason.TARGET_UNAVAILABLE);
        var state = level.getBlockState(p);
        if (!state.is(Blocks.WHEAT) || !((CropBlock)Blocks.WHEAT).isMaxAge(state))
            return new Harvest(false, List.of(), Reason.TARGET_INVALID);
        List<ItemStack> drops = Block.getDrops(state, level, p, null, v, ItemStack.EMPTY);
        if (!level.setBlock(p, Blocks.AIR.defaultBlockState(), 3))
            return new Harvest(false, List.of(), Reason.ACTION_FAILED);
        List<Drop> wheat = new ArrayList<>();
        boolean failedSpawn = false;
        for (ItemStack stack : drops) {
            if (stack.isEmpty()) continue;
            ItemEntity entity = new ItemEntity(level, p.getX()+0.5, p.getY()+0.25, p.getZ()+0.5, stack.copy());
            entity.setDefaultPickUpDelay();
            if(stack.is(Items.WHEAT)) {
                UUID originalRun=GatewayControl.owner(v);
                if(originalRun!=null) {
                    CropDrops.reserve(entity,v,()->GatewayControl.holds(v,originalRun));
                }
            }
            dev.aivillages.fabric.runtime.evidence.HarvestBirthScope.spawned(entity);
            if (!level.addFreshEntity(entity)) { failedSpawn = true; continue; }
            if (stack.is(Items.WHEAT)) wheat.add(new Drop(entity.getUUID(), stack.getCount()));
        }
        return new Harvest(true, wheat, failedSpawn ? Reason.ACTION_FAILED : null);
    }
    @Override public DropState dropped(UUID entityId) {
        Entity e = level.getEntity(entityId);
        if (!(e instanceof ItemEntity item) || item.isRemoved())
            return new DropState(ObservationStatus.ABSENT,
                    new Cell(dimension(), 0, 0, 0), 0);
        BlockPos p = item.blockPosition();
        if (!loaded(p)) return new DropState(ObservationStatus.UNKNOWN,
                new Cell(dimension(), p.getX(), p.getY(), p.getZ()), 0);
        return new DropState(ObservationStatus.PRESENT,
                new Cell(dimension(), p.getX(), p.getY(), p.getZ()),
                item.getItem().is(Items.WHEAT) ? item.getItem().getCount() : 0);
    }
    @Override public Pickup pickup(ActorRef actor, UUID dropId, int expectedRemaining) {
        Villager v = villager(actor);
        Entity e = level.getEntity(dropId);
        if (v == null || !(e instanceof ItemEntity item) || !item.isAlive()
                || !loaded(item.blockPosition())) return new Pickup(0, 0, Reason.STALE_OBSERVATION);
        BlockPos p = item.blockPosition();
        if (!level.mayInteract(v, p) || !level.getGameRules().get(GameRules.MOB_GRIEFING))
            return new Pickup(0, expectedRemaining, Reason.AUTHORITY_DENIED);
        ItemStack stack = item.getItem();
        if (!stack.is(Items.WHEAT) || stack.getCount() != expectedRemaining)
            return new Pickup(0, expectedRemaining, Reason.STALE_OBSERVATION);
        if (item.hasPickUpDelay() || !canReach(v, item.position(), p)) {
            if (Boolean.getBoolean("cognitivecraft.gametest.trace"))
                System.out.println("IMP-007 pickup trace delay=" + item.hasPickUpDelay()
                        + " actor=" + v.position() + " drop=" + item.position()
                        + " target=" + p + " reach=" + canReach(v, item.position(), p)
                        + " tick=" + level.getGameTime());
            return new Pickup(0, expectedRemaining, Reason.TARGET_UNAVAILABLE);
        }
        ItemStack remainder = v.getInventory().addItem(stack.copy());
        int moved = stack.getCount() - remainder.getCount();
        if (moved <= 0) return new Pickup(0, expectedRemaining, Reason.TARGET_UNAVAILABLE);
        if (remainder.isEmpty()) item.discard();
        else item.setItem(remainder);
        v.getInventory().setChanged();
        return new Pickup(moved, remainder.getCount(), null);
    }
    @Override public Transfer transferOne(ActorRef actor, ContainerRef destination) {
        Villager v = villager(actor);
        BlockPos p = new BlockPos(destination.x(), destination.y(), destination.z());
        if (v == null || !destination.dimension().equals(dimension()) || !loaded(p))
            return new Transfer(0, Reason.TARGET_UNAVAILABLE);
        if (!level.mayInteract(v, p) || !level.getGameRules().get(GameRules.MOB_GRIEFING))
            return new Transfer(0, Reason.AUTHORITY_DENIED);
        if (!canReach(v, p)) return new Transfer(0, Reason.TARGET_UNAVAILABLE);
        Container container = box(p);
        if (container == null) return new Transfer(0, Reason.TARGET_INVALID);
        var inventory = v.getInventory();
        int actorSlot = -1;
        for (int i = 0; i < inventory.getContainerSize(); i++)
            if (inventory.getItem(i).is(Items.WHEAT) && !inventory.getItem(i).isEmpty()) {
                actorSlot = i; break;
            }
        if (actorSlot < 0) return new Transfer(0, Reason.RESOURCE_MISSING);
        ItemStack one = new ItemStack(Items.WHEAT, 1);
        int targetSlot = -1;
        for (int i = 0; i < container.getContainerSize(); i++) {
            ItemStack current = container.getItem(i);
            if (!container.canPlaceItem(i, one)) continue;
            if (current.isEmpty() || ItemStack.isSameItemSameComponents(current, one)
                    && current.getCount() < Math.min(current.getMaxStackSize(),
                    container.getMaxStackSize(current))) {
                targetSlot = i; break;
            }
        }
        if (targetSlot < 0) return new Transfer(0, Reason.TARGET_UNAVAILABLE);
        inventory.removeItem(actorSlot, 1);
        ItemStack current = container.getItem(targetSlot);
        if (current.isEmpty()) container.setItem(targetSlot, one);
        else { current.grow(1); container.setChanged(); }
        inventory.setChanged();
        container.setChanged();
        return new Transfer(1, null);
    }
}
