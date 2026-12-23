package dev.aivillages.fabric;

import com.mojang.brigadier.arguments.BoolArgumentType;
import com.mojang.brigadier.arguments.IntegerArgumentType;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.builder.ArgumentBuilder;
import com.mojang.brigadier.builder.LiteralArgumentBuilder;
import com.mojang.brigadier.context.CommandContext;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import com.mojang.brigadier.suggestion.Suggestions;
import com.mojang.brigadier.suggestion.SuggestionsBuilder;
import dev.aivillages.core.kernel.BootstrapController;
import dev.aivillages.core.kernel.JobHistory;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.fabric.storage.StorageRegistration;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.network.chat.Component;
import net.minecraft.server.permissions.Permissions;
import net.minecraft.world.entity.npc.villager.Villager;

import java.util.Comparator;
import java.util.Locale;
import java.util.UUID;
import com.mojang.brigadier.arguments.LongArgumentType;
import java.util.concurrent.CompletableFuture;
import java.util.function.Supplier;
import java.util.regex.Pattern;

import static net.minecraft.commands.Commands.argument;
import static net.minecraft.commands.Commands.literal;

/** Registered structured operator interface; no generated game commands are executed. */
final class KernelCommands {
    private final Supplier<KernelSession> sessions;
    private final java.util.function.Consumer<dev.aivillages.core.kernel.LanguageRequests.View> interpretations;
    private static final Pattern STORAGE_PHRASE = Pattern.compile(
            "register this (chest|barrel) as (.{1,64})['’]s (default|food|materials|output) (chest|barrel)\\.?",
            Pattern.CASE_INSENSITIVE);
    private KernelCommands(Supplier<KernelSession> sessions,
                           java.util.function.Consumer<dev.aivillages.core.kernel.LanguageRequests.View> interpretations) {
        this.sessions = sessions;
        this.interpretations = interpretations;
    }
    @FunctionalInterface private interface Action {
        int run(CommandContext<CommandSourceStack> context, KernelSession kernel)
                throws CommandSyntaxException;
    }
    static void attach(LiteralArgumentBuilder<CommandSourceStack> root) {
        attach(root, AiVillages::kernel);
    }
    /** The real command tree can target an isolated fixture's production composition root. */
    static void attach(LiteralArgumentBuilder<CommandSourceStack> root, Supplier<KernelSession> sessions) {
        attach(root, sessions, view -> { });
    }
    /** Observes the ticket returned by the real command, without a second dispatch. */
    static void attach(LiteralArgumentBuilder<CommandSourceStack> root, Supplier<KernelSession> sessions,
                       java.util.function.Consumer<dev.aivillages.core.kernel.LanguageRequests.View> interpretations) {
        new KernelCommands(sessions, interpretations).attachCommands(root);
    }
    private LiteralArgumentBuilder<CommandSourceStack> assistanceCommands() {
        var root = argument("assistance-root",StringArgumentType.word()).executes(c -> safe(c,(ctx,session) -> {
            tell(ctx,session.assistance(ctx.getSource().getPlayerOrException(),uuid(ctx,"assistance-root")));
            return 1;
        }));
        var done = literal("done").executes(c -> safe(c,(ctx,session) -> {
            tell(ctx,session.assistanceReply(ctx.getSource().getPlayerOrException(),uuid(ctx,"assistance-root"),
                    uuid(ctx,"assistance-question"),LongArgumentType.getLong(ctx,"assistance-revision")));
            return 1;
        }));
        return literal("assistance").then(root.then(argument("assistance-question",StringArgumentType.word())
                .then(argument("assistance-revision",LongArgumentType.longArg(1,9_007_199_254_740_991L)).then(done))));
    }

    /** Two product names with destinations, and the supply chest. No executable identifiers. */
    private LiteralArgumentBuilder<CommandSourceStack> procedure() {
        String[] fields = {"left-product", "left-x", "left-y", "left-z", "right-product",
                "right-x", "right-y", "right-z", "from", "stock-x", "stock-y", "stock-z"};
        ArgumentBuilder<CommandSourceStack, ?> tail = argument("stock-z", IntegerArgumentType.integer())
                .executes(c -> safe(c, (ctx, session) -> {
                    var player = ctx.getSource().getPlayerOrException();
                    var dimension = player.level().dimension().identifier().toString();
                    var result = session.procedure(player, uuid(ctx, "actor-id"),
                            container(ctx, dimension, "stock"), StringArgumentType.getString(ctx, "left-product"),
                            container(ctx, dimension, "left"), StringArgumentType.getString(ctx, "right-product"),
                            container(ctx, dimension, "right"));
                    tell(ctx, "run=" + result.id() + " accepted=" + result.accepted()
                            + (result.reason() == null ? "" : " reason=" + result.reason()));
                    return result.accepted() ? 1 : 0;
                }));
        for (int i = fields.length - 2; i >= 0; i--) {
            String key = fields[i];
            if (key.equals("from")) tail = literal(key).then(tail);
            else if (key.endsWith("-product")) tail = argument(key, StringArgumentType.word()).then(tail);
            else tail = argument(key, IntegerArgumentType.integer()).then(tail);
        }
        return literal("procedure").then(argument("actor-id", StringArgumentType.word())
                .suggests(this::suggestCitizenIds).then(tail));
    }

    private static dev.aivillages.core.kernel.Contracts.ContainerRef container(
            CommandContext<CommandSourceStack> context, String dimension, String prefix) {
        return new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,
                IntegerArgumentType.getInteger(context, prefix + "-x"),
                IntegerArgumentType.getInteger(context, prefix + "-y"),
                IntegerArgumentType.getInteger(context, prefix + "-z"));
    }

    private void attachCommands(LiteralArgumentBuilder<CommandSourceStack> root) {
        var kernel = literal("kernel");
        kernel.then(procedure());
        kernel.then(literal("learned").then(argument("worker", StringArgumentType.string())
                .suggests(this::suggestCitizenIds)
                .then(argument("work", StringArgumentType.greedyString())
                        .suggests(this::suggestLearned)
                        .executes(c -> safe(c, (ctx, session) -> {
                            var player = ctx.getSource().getPlayerOrException();
                            var actor = session.conversationActor(player, StringArgumentType.getString(ctx, "worker"));
                            tell(ctx, session.learned(player, actor, StringArgumentType.getString(ctx, "work")));
                            return 1;
                        })))));
        kernel.then(literal("personal-learning").then(argument("actor-id", StringArgumentType.word())
                .suggests(this::suggestCitizenIds)
                .executes(ctx -> {
                    tell(ctx, "This citizen will stop using shared methods and keep personal grants. "
                            + "This change is permanent. Append confirm to opt in.");
                    return 1;
                })
                .then(literal("confirm").executes(ctx -> safe(ctx, (c, session) -> {
                    var player = c.getSource().getPlayerOrException();
                    var citizen = session.citizen(player, uuid(c, "actor-id"));
                    var server = player.level().getServer();
                    session.requirePersonalLearning(citizen.actor(), citizen.owner()).whenComplete((result, error) ->
                            server.execute(() -> tell(c, "personal-learning="
                                    + (error == null ? result.code().name() : "UNAVAILABLE"))));
                    return 1;
                })))));
        kernel.then(storageCommands());
        if (KernelSession.nativeLogisticsEnabled()) kernel.then(logisticsCommands());
        if (KernelSession.nativeAssistanceEnabled()) kernel.then(assistanceCommands());
        if (KernelSession.conversationEnabled()) {
            kernel.then(literal("chat").then(argument("chat-citizen", StringArgumentType.string())
                    .then(argument("chat-message", StringArgumentType.greedyString()).executes(c -> safe(c, (ctx, session) -> {
                        String reply = session.conversation(ctx.getSource().getPlayerOrException(),
                                StringArgumentType.getString(ctx, "chat-citizen"), StringArgumentType.getString(ctx, "chat-message"));
                        if (reply != null) tell(ctx, reply);
                        return 1;
                    })))));
        }
        kernel.then(literal("activities").executes(c -> safe(c, (ctx, session) -> {
            tell(ctx, "activities=" + session.activities(ctx.getSource().getPlayerOrException(), 0, 4)); return 1;
        })).then(argument("offset", IntegerArgumentType.integer(0,JobHistory.JOBS+64)).executes(c -> safe(c, (ctx, session) -> {
            tell(ctx, "activities=" + session.activities(ctx.getSource().getPlayerOrException(),
                    IntegerArgumentType.getInteger(ctx,"offset"), 4)); return 1;
        }))));
        kernel.then(literal("activity").then(argument("root-job-id",StringArgumentType.word())
                .executes(c -> safe(c, (ctx, session) -> {
                    var v = session.activity(ctx.getSource().getPlayerOrException(), uuid(ctx,"root-job-id"));
                    tell(ctx, "activity="+v.root()+" goal="+v.goal()+" principal="+v.authorizingPrincipal()
                            +" villager="+v.responsible()+" generation="+v.executionGeneration()+" state="+v.state()
                            +" owner="+v.route()+" recoveryOwner="+v.recoveryOwner()+" process="+v.process()
                            +" blocker="+v.blocker()+" reason="+v.jobReason()+" cancellation="+v.cancellationIntent()
                            +" verifiedLegacyQuantity="+v.verifiedLegacyQuantity()+" progress="+v.progressEvidence()
                            +" physical="+v.physicalEvidence()
                            +(v.progress()==null?"":" checkpoints="+v.progress().verifiedCheckpoints()+"/"+v.progress().plannedSteps()
                            +" checklist="+v.progress().checkpoints().stream().map(p->p.step()+":"+p.quantity()+":"+p.evidence()).toList()
                            +" remaining="+v.progress().remainingGoal()+" next="+v.progress().next()+" deadline="+v.progress().originalDeadline()
                            +" nativeSettlement="+v.progress().availability().previousEffectsSettled()
                            +" currentStock="+(v.progress().availability().known()?v.progress().availability().destinationQuantity():"unknown"))); return 1;
                }))));
        for(boolean planned:new boolean[]{false,true}) {
        var production=literal(planned?"production-activity":"craft");
        var productionCitizen=argument("production-citizen",StringArgumentType.word());
        var productionRecipe=argument("production-recipe",StringArgumentType.string());
        var productionQuantity=argument("production-quantity",IntegerArgumentType.integer(1,64));
        String[] productionPoint={"production-sx","production-sy","production-sz","production-dx","production-dy",
                "production-dz","production-tx","production-ty","production-tz","second-x","second-y","second-z"};
        ArgumentBuilder<CommandSourceStack,?> productionTail=null;
        for(int i=productionPoint.length-1;i>=0;i--) {
            var coordinate=argument(productionPoint[i],IntegerArgumentType.integer());
            if(productionTail!=null)coordinate.then(productionTail);
            if(i==5 || i==8 || i==11) {
                int length=i+1;
                coordinate.executes(c->safe(c,(ctx,session)->{
                    var points=new int[length];
                    for(int index=0;index<length;index++)points[index]=IntegerArgumentType.getInteger(ctx,productionPoint[index]);
                    var caller=ctx.getSource().getPlayerOrException();
                    var citizen=uuid(ctx,"production-citizen");
                    var output=StringArgumentType.getString(ctx,"production-recipe");
                    int quantity=IntegerArgumentType.getInteger(ctx,"production-quantity");
                    var submitted=planned ? session.queueProduction(caller,citizen,output,quantity,points)
                            : session.requestCraft(caller,citizen,output,quantity,points,false);
                    tell(ctx,(planned?"activity=":"run=")+submitted.id()+" accepted="+submitted.accepted()
                            +(planned || submitted.reason()!=null?" reason="+submitted.reason():""));
                    return submitted.accepted()?1:0;
                }));
            }
            productionTail=coordinate;
        }
        kernel.then(production.then(productionCitizen.then(productionRecipe.then(productionQuantity.then(productionTail)))));
        }
        kernel.then(literal("enroll")
                .requires(source -> source.permissions().hasPermission(Permissions.COMMANDS_GAMEMASTER))
                .executes(context -> safe(context, (c, session) -> {
                    var player = c.getSource().getPlayerOrException();
                    var selected = player.level().getEntitiesOfClass(Villager.class,
                            player.getBoundingBox().inflate(6),
                            villager -> villager.isAlive() && !villager.isBaby()
                                    && !AiVillages.controls(villager)
                                    && !session.enrolled(villager)
                                    && (AiVillages.session() == null || AiVillages.session()
                                            .agents().stream().noneMatch(agent -> agent.entityId
                                                    .equals(villager.getUUID().toString()))))
                            .stream().min(Comparator.comparingDouble(player::distanceToSqr))
                            .orElseThrow(() -> new IllegalArgumentException(
                                    "Stand within 6 blocks of an unclaimed adult villager"));
                    var actor = session.enroll(player, selected);
                    tell(c, "Kernel actor=" + actor.citizenId() + " entity=" + actor.entityId()
                            + " scope=" + session.scope(player.getUUID())
                            + " (persisting enrollment)");
                    return 1;
                })));
        String[] names = {"from-x", "from-y", "from-z", "to-x", "to-y", "to-z",
                "container-x", "container-y", "container-z"};
        ArgumentBuilder<CommandSourceStack, ?> coords = argument(names[8],
                IntegerArgumentType.integer()).executes(c -> safe(c, (ctx, session) -> {
            int[] at = new int[9];
            for (int index = 0; index < at.length; index++)
                at[index] = IntegerArgumentType.getInteger(ctx, names[index]);
            var result = session.harvest(ctx.getSource().getPlayerOrException(),
                    uuid(ctx, "actor-id"), IntegerArgumentType.getInteger(ctx, "amount"),
                    at[0], at[1], at[2], at[3], at[4], at[5], at[6], at[7], at[8]);
            tell(ctx, "run=" + result.id() + " accepted=" + result.accepted()
                    + (result.reason() == null ? "" : " reason=" + result.reason()));
            return result.accepted() ? 1 : 0;
        }));
        for (int index = names.length - 2; index >= 0; index--)
            coords = argument(names[index], IntegerArgumentType.integer()).then(coords);
        kernel.then(literal("harvest")
                .then(argument("actor-id", StringArgumentType.word())
                        .suggests(this::suggestCitizenIds)
                        .then(argument("amount", IntegerArgumentType.integer()).then(coords))));
        for (String command : new String[]{"gather-oak", "gather-birch", "gather-log"}) {
            ArgumentBuilder<CommandSourceStack, ?> tail = argument(names[8], IntegerArgumentType.integer())
                    .executes(c -> safe(c, (ctx, session) -> {
                        int[] at = new int[9];
                        for (int i=0; i<at.length; i++) at[i] = IntegerArgumentType.getInteger(ctx,names[i]);
                        var player = ctx.getSource().getPlayerOrException();
                        var actor = uuid(ctx,"actor-id");
                        int amount = IntegerArgumentType.getInteger(ctx,"amount");
                        var result = switch (command) {
                            case "gather-birch" -> session.gatherBirch(player,actor,amount,at[0],at[1],at[2],at[3],at[4],at[5],at[6],at[7],at[8]);
                            case "gather-oak" -> session.gatherOak(player,actor,amount,at[0],at[1],at[2],at[3],at[4],at[5],at[6],at[7],at[8]);
                            default -> session.gatherLog(player,actor,StringArgumentType.getString(ctx,"material"),amount,at);
                        };
                        tell(ctx,"run="+result.id()+" accepted="+result.accepted()+(result.reason()==null ? "" : " reason="+result.reason()));
                        return result.accepted() ? 1 : 0;
                    }));
            for (int i=names.length-2; i>=0; i--) tail=argument(names[i],IntegerArgumentType.integer()).then(tail);
            tail=argument("amount",IntegerArgumentType.integer(1,dev.aivillages.core.kernel.OakLogDelivery.MAX_AMOUNT)).then(tail);
            if (command.equals("gather-log")) tail=argument("material",StringArgumentType.word()).then(tail);
            kernel.then(literal(command).then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(tail)));
        }
        for(String recipe:new String[]{"planks","birch-planks","sticks","tables"}) {
        String[] plankNames={"source-x","source-y","source-z","chest-x","chest-y","chest-z"};
        ArgumentBuilder<CommandSourceStack, ?> plankCoords=argument(plankNames[5],IntegerArgumentType.integer())
                .executes(c->safe(c,(ctx,session)->{
                    int[] at=new int[6];for(int i=0;i<at.length;i++)at[i]=IntegerArgumentType.getInteger(ctx,plankNames[i]);
                    var result=recipe.equals("birch-planks") ? session.makeBirchPlanks(ctx.getSource().getPlayerOrException(),uuid(ctx,"actor-id"),
                            IntegerArgumentType.getInteger(ctx,"amount"),at[0],at[1],at[2],at[3],at[4],at[5]) : recipe.equals("tables") ? session.makeTables(ctx.getSource().getPlayerOrException(),uuid(ctx,"actor-id"),
                            IntegerArgumentType.getInteger(ctx,"amount"),at[0],at[1],at[2],at[3],at[4],at[5])
                            : recipe.equals("sticks") ? session.makeSticks(ctx.getSource().getPlayerOrException(),uuid(ctx,"actor-id"),
                            IntegerArgumentType.getInteger(ctx,"amount"),at[0],at[1],at[2],at[3],at[4],at[5])
                            : session.makePlanks(ctx.getSource().getPlayerOrException(),uuid(ctx,"actor-id"),
                            IntegerArgumentType.getInteger(ctx,"amount"),at[0],at[1],at[2],at[3],at[4],at[5]);
                    tell(ctx,"run="+result.id()+" accepted="+result.accepted()+(result.reason()==null ? "" : " reason="+result.reason()));
                    return result.accepted() ? 1 : 0;
                }));
        for(int i=4;i>=0;i--)plankCoords=argument(plankNames[i],IntegerArgumentType.integer()).then(plankCoords);
        kernel.then(literal("make-"+recipe).then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds)
                .then(argument("amount",IntegerArgumentType.integer(1,recipe.equals("tables") ? 4 : 64)).then(plankCoords))));
        }
        String[] variantNames = {"source-x", "source-y", "source-z", "chest-x", "chest-y", "chest-z"};
        ArgumentBuilder<CommandSourceStack, ?> variantCoords = argument(variantNames[5], IntegerArgumentType.integer())
                .executes(c -> safe(c, (ctx, session) -> {
                    int[] at = new int[6];
                    for (int i = 0; i < at.length; i++) at[i] = IntegerArgumentType.getInteger(ctx, variantNames[i]);
                    var result = session.makeVariantPlanks(ctx.getSource().getPlayerOrException(),
                            StringArgumentType.getString(ctx, "material"), uuid(ctx, "actor-id"),
                            IntegerArgumentType.getInteger(ctx, "amount"), at[0], at[1], at[2], at[3], at[4], at[5]);
                    tell(ctx, "run=" + result.id() + " accepted=" + result.accepted()
                            + (result.reason() == null ? "" : " reason=" + result.reason()));
                    return result.accepted() ? 1 : 0;
                }));
        for (int i = variantNames.length - 2; i >= 0; i--)
            variantCoords = argument(variantNames[i], IntegerArgumentType.integer()).then(variantCoords);
        kernel.then(literal("make-variant-planks").then(argument("material", StringArgumentType.word())
                .then(argument("actor-id", StringArgumentType.word()).suggests(this::suggestCitizenIds)
                .then(argument("amount", IntegerArgumentType.integer(1, 64)).then(variantCoords)))));
        String[] birchNames={"source-x","source-y","source-z","dest-x","dest-y","dest-z","log-min-x","log-min-y","log-min-z","log-max-x","log-max-y","log-max-z"};
        ArgumentBuilder<CommandSourceStack,?> birchCoords=argument(birchNames[11],IntegerArgumentType.integer()).executes(c->safe(c,(ctx,session)->{
            int[] at=new int[12];for(int i=0;i<12;i++)at[i]=IntegerArgumentType.getInteger(ctx,birchNames[i]);
            var player=ctx.getSource().getPlayerOrException();String dimension=player.level().dimension().identifier().toString();
            var result=session.composeBirchPlanks(player,uuid(ctx,"actor-id"),IntegerArgumentType.getInteger(ctx,"amount"),
                    new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[0],at[1],at[2]),new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[3],at[4],at[5]),
                    new dev.aivillages.core.kernel.Contracts.Cuboid(dimension,at[6],at[7],at[8],at[9],at[10],at[11]));
            tell(ctx,"job="+result.id()+" accepted="+result.accepted()+(result.reason()==null ? "" : " reason="+result.reason()));return result.accepted()?1:0;
        }));
        for(int i=10;i>=0;i--)birchCoords=argument(birchNames[i],IntegerArgumentType.integer()).then(birchCoords);
        kernel.then(literal("compose-birch-planks").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(argument("amount",IntegerArgumentType.integer(1,64)).then(birchCoords))));
        String[] axeNames={"source-x","source-y","source-z","dest-x","dest-y","dest-z","table-x","table-y","table-z"};
        ArgumentBuilder<CommandSourceStack,?> axeCoords=argument(axeNames[8],IntegerArgumentType.integer()).executes(c->safe(c,(ctx,session)->{
            int[] at=new int[9];for(int i=0;i<9;i++)at[i]=IntegerArgumentType.getInteger(ctx,axeNames[i]);
            var result=session.makeAxes(ctx.getSource().getPlayerOrException(),uuid(ctx,"actor-id"),IntegerArgumentType.getInteger(ctx,"amount"),at[0],at[1],at[2],at[3],at[4],at[5],at[6],at[7],at[8]);
            tell(ctx,"run="+result.id()+" accepted="+result.accepted()+(result.reason()==null ? "" : " reason="+result.reason()));return result.accepted() ? 1 : 0;
        }));
        for(int i=7;i>=0;i--)axeCoords=argument(axeNames[i],IntegerArgumentType.integer()).then(axeCoords);
        kernel.then(literal("make-axes").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(argument("amount",IntegerArgumentType.integer(1,4)).then(axeCoords))));
        String[] composeNames={"source-x","source-y","source-z","dest-x","dest-y","dest-z","table-x","table-y","table-z","oak-min-x","oak-min-y","oak-min-z","oak-max-x","oak-max-y","oak-max-z"};
        ArgumentBuilder<CommandSourceStack,?> composeCoords=argument(composeNames[14],IntegerArgumentType.integer())
                .executes(c->safe(c,(ctx,session)->composeAxes(ctx,session,composeNames,false,false)))
                .then(literal("use-held-sticks").executes(c->safe(c,(ctx,session)->composeAxes(ctx,session,composeNames,true,false))))
                .then(literal("sticks-from").then(argument("stick-x",IntegerArgumentType.integer())
                        .then(argument("stick-y",IntegerArgumentType.integer()).then(argument("stick-z",IntegerArgumentType.integer())
                                .executes(c->safe(c,(ctx,session)->composeAxes(ctx,session,composeNames,false,true)))))));
        for(int i=13;i>=0;i--)composeCoords=argument(composeNames[i],IntegerArgumentType.integer()).then(composeCoords);
        kernel.then(literal("compose-axes").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(argument("amount",IntegerArgumentType.integer(1,4)).then(composeCoords))));
        String[] tableNames={"source-x","source-y","source-z","dest-x","dest-y","dest-z","oak-min-x","oak-min-y","oak-min-z","oak-max-x","oak-max-y","oak-max-z"};
        ArgumentBuilder<CommandSourceStack,?> tableCoords=argument(tableNames[11],IntegerArgumentType.integer()).executes(c->safe(c,(ctx,session)->{
            int[] at=new int[12];for(int i=0;i<12;i++)at[i]=IntegerArgumentType.getInteger(ctx,tableNames[i]);
            var player=ctx.getSource().getPlayerOrException();String dim=player.level().dimension().identifier().toString();
            var result=session.composeTables(player,uuid(ctx,"actor-id"),IntegerArgumentType.getInteger(ctx,"amount"),
                    new dev.aivillages.core.kernel.Contracts.ContainerRef(dim,at[0],at[1],at[2]),new dev.aivillages.core.kernel.Contracts.ContainerRef(dim,at[3],at[4],at[5]),
                    new dev.aivillages.core.kernel.Contracts.Cuboid(dim,at[6],at[7],at[8],at[9],at[10],at[11]));
            tell(ctx,"job="+result.id()+" accepted="+result.accepted()+(result.reason()==null?"":" reason="+result.reason()));return result.accepted()?1:0;
        }));
        for(int i=10;i>=0;i--)tableCoords=argument(tableNames[i],IntegerArgumentType.integer()).then(tableCoords);
        kernel.then(literal("compose-tables").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(argument("amount",IntegerArgumentType.integer(1,4)).then(tableCoords))));
        String[] placeNames={"source-x","source-y","source-z","target-x","target-y","target-z"};
        ArgumentBuilder<CommandSourceStack,?> placeCoords=argument(placeNames[5],IntegerArgumentType.integer())
                .executes(c->safe(c,(ctx,session)->placeTable(ctx,session,placeNames,false)))
                .then(literal("use-held-table").executes(c->safe(c,(ctx,session)->placeTable(ctx,session,placeNames,true))));
        for(int i=4;i>=0;i--)placeCoords=argument(placeNames[i],IntegerArgumentType.integer()).then(placeCoords);
        kernel.then(literal("place-table").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(placeCoords)));
        ArgumentBuilder<CommandSourceStack,?> provisionCoords=argument(composeNames[14],IntegerArgumentType.integer()).executes(c->safe(c,(ctx,session)->{
            int[] at=new int[15];for(int i=0;i<15;i++)at[i]=IntegerArgumentType.getInteger(ctx,composeNames[i]);
            var player=ctx.getSource().getPlayerOrException();String dim=player.level().dimension().identifier().toString();
            var result=session.provisionAxe(player,uuid(ctx,"actor-id"),new dev.aivillages.core.kernel.Contracts.ContainerRef(dim,at[0],at[1],at[2]),new dev.aivillages.core.kernel.Contracts.ContainerRef(dim,at[3],at[4],at[5]),
                    new dev.aivillages.core.kernel.Contracts.FacilityRef(dim,at[6],at[7],at[8]),new dev.aivillages.core.kernel.Contracts.Cuboid(dim,at[9],at[10],at[11],at[12],at[13],at[14]));
            tell(ctx,"job="+result.id()+" accepted="+result.accepted()+(result.reason()==null?"":" reason="+result.reason()));return result.accepted()?1:0;
        }));
        for(int i=13;i>=0;i--)provisionCoords=argument(composeNames[i],IntegerArgumentType.integer()).then(provisionCoords);
        kernel.then(literal("provision-axe").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds).then(provisionCoords)));
        ArgumentBuilder<CommandSourceStack, ?> queueCoords=argument(names[8],IntegerArgumentType.integer())
                .executes(c->safe(c,(ctx,session)->{
                    int[] at=new int[9];for(int i=0;i<at.length;i++)at[i]=IntegerArgumentType.getInteger(ctx,names[i]);
                    var player=ctx.getSource().getPlayerOrException();var dimension=player.level().dimension().identifier().toString();
                    var queued=session.queueHarvest(player,uuid(ctx,"actor-id"),IntegerArgumentType.getInteger(ctx,"amount"),
                            new dev.aivillages.core.kernel.Contracts.Cuboid(dimension,at[0],at[1],at[2],at[3],at[4],at[5]),
                            new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[6],at[7],at[8]));
                    tell(ctx,"job="+queued.id()+" accepted="+queued.accepted()+(queued.reason()==null?"":" reason="+queued.reason()));
                    return queued.accepted()?1:0;
                }));
        for(int i=names.length-2;i>=0;i--)queueCoords=argument(names[i],IntegerArgumentType.integer()).then(queueCoords);
        kernel.then(literal("queue").then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds)
                .then(argument("amount",IntegerArgumentType.integer()).then(queueCoords))));
        kernel.then(literal("job-status").then(argument("job-id",StringArgumentType.word())
                .suggests((c,b)->suggestJobIds(c,b,false)).executes(c->safe(c,(ctx,session)->{
                    var job=session.queuedJob(ctx.getSource().getPlayerOrException(),uuid(ctx,"job-id"));
                    tell(ctx,"job="+job.id()+" state="+job.state()+" delivered="+job.fulfilled()+" reason="+job.reason());return 1;
                }))));
        kernel.then(literal("job-cancel").then(argument("job-id",StringArgumentType.word())
                .suggests((c,b)->suggestJobIds(c,b,true)).executes(c->safe(c,(ctx,session)->{
                    var change=session.cancelQueuedJob(ctx.getSource().getPlayerOrException(),uuid(ctx,"job-id"));
                    tell(ctx,"job="+uuid(ctx,"job-id")+" cancellation="+change.accepted()+" reason="+change.reason());return change.accepted()?1:0;
                }))));
        kernel.then(literal("job-handoff").then(argument("job-id",StringArgumentType.word())
                .then(argument("revision",LongArgumentType.longArg(0)).then(argument("generation",LongArgumentType.longArg(1))
                .then(argument("actor-id",StringArgumentType.word()).suggests(this::suggestCitizenIds)
                .executes(c->safe(c,(ctx,session)->{
                    boolean accepted=session.handoffJoinedJob(ctx.getSource().getPlayerOrException(),uuid(ctx,"job-id"),
                            LongArgumentType.getLong(ctx,"revision"),LongArgumentType.getLong(ctx,"generation"),uuid(ctx,"actor-id"));
                    tell(ctx,"job="+uuid(ctx,"job-id")+" handoff="+accepted);return accepted?1:0;
                })))))));
        kernel.then(literal("job-resume").then(argument("job-id",StringArgumentType.word())
                .executes(c->safe(c,(ctx,session)->{
                    boolean accepted=session.resumeJoinedJob(ctx.getSource().getPlayerOrException(),uuid(ctx,"job-id"));
                    tell(ctx,"job="+uuid(ctx,"job-id")+" resume="+accepted);return accepted?1:0;
                }))));
        kernel.then(literal("status").then(argument("run-id", StringArgumentType.word())
                .suggests((context, builder) -> suggestRunOrTicketIds(context, builder, false))
                .executes(c -> safe(c, (ctx, session) -> {
                    var player = ctx.getSource().getPlayerOrException();
                    var id = uuid(ctx, "run-id");
                    var interpretation = session.interpretationStatus(player, id);
                    tell(ctx, interpretation == null ? describe(session.status(player, id)) : interpretation.describe());
                    return 1;
                }))));
        kernel.then(literal("cancel").then(argument("run-id", StringArgumentType.word())
                .suggests((context, builder) -> suggestRunOrTicketIds(context, builder, true))
                .executes(c -> safe(c, (ctx, session) -> {
                    var player = ctx.getSource().getPlayerOrException();
                    var id = uuid(ctx, "run-id");
                    var interpretation = session.cancelInterpretation(player, id);
                    tell(ctx, interpretation == null ? describe(session.cancel(player, id)) : interpretation.describe());
                    return 1;
                }))));
        kernel.then(literal("inference")
                .requires(source -> source.permissions().hasPermission(Permissions.COMMANDS_GAMEMASTER))
                .then(argument("enabled", BoolArgumentType.bool())
                        .executes(c -> safe(c, (ctx, session) -> {
                            boolean enabled = BoolArgumentType.getBool(ctx, "enabled");
                            session.inference(enabled);
                            tell(ctx, "Kernel inference admission=" + enabled);
                            return 1;
                        }))));
        kernel.then(literal("catalog").executes(c -> safe(c, (ctx, session) -> {
            tell(ctx, session.catalog(ctx.getSource().getPlayerOrException()));
            return 1;
        })));
        kernel.then(literal("name").then(argument("actor-id", StringArgumentType.word())
                .suggests(this::suggestCitizenIds)
                .then(argument("name", StringArgumentType.greedyString()).executes(c -> safe(c, (ctx, session) -> {
                    var changed = session.name(ctx.getSource().getPlayerOrException(), uuid(ctx, "actor-id"),
                            StringArgumentType.getString(ctx, "name"));
                    if (!changed.accepted()) {
                        ctx.getSource().sendFailure(Component.literal("Name: " + changed.reason()));
                        return 0;
                    }
                    tell(ctx, "citizen=" + changed.citizen().actor().citizenId() + " name="
                            + changed.citizen().displayName() + (changed.pending() ? " (saving name)" : ""));
                    return 1;
                })))));
        kernel.then(literal("citizens").executes(c -> safe(c, (ctx, session) -> {
            var page = session.citizens(ctx.getSource().getPlayerOrException());
            tell(ctx, "citizens=" + page.citizens().stream().map(address ->
                    (address.displayName() == null ? "unnamed" : address.displayName())
                            + " id=" + address.actor().citizenId() + " availability=" + address.availability())
                    .toList() + " more=" + page.more());
            return 1;
        })));
        kernel.then(literal("ask").then(argument("message", StringArgumentType.greedyString())
                .executes(c -> safe(c, (ctx, session) -> {
                    var view = session.ask(ctx.getSource().getPlayerOrException(),
                            StringArgumentType.getString(ctx, "message"));
                    interpretations.accept(view);
                    tell(ctx, view.describe());
                    return view.phase() == dev.aivillages.core.kernel.LanguageRequests.Phase.INTERPRETING ? 1 : 0;
                }))));
        kernel.then(literal("blueprint-store").then(argument("json",StringArgumentType.greedyString())
                .executes(c->safe(c,(ctx,session)->{
                    String json=StringArgumentType.getString(ctx,"json");
                    session.storeBlueprint(ctx.getSource().getPlayerOrException(),json,"explicit-command")
                            .whenComplete((v,f)->tell(ctx,f==null?"blueprint="+(v.ref()==null?"none":v.ref().sha256())+" status="+v.status():"Blueprint unavailable"));
                    return 1;
                }))));
        String[] materialCoords={"origin-x","origin-y","origin-z","site-min-x","site-min-y","site-min-z",
                "site-max-x","site-max-y","site-max-z","input-x","input-y","input-z","staging-x","staging-y","staging-z",
                "oak-min-x","oak-min-y","oak-min-z","oak-max-x","oak-max-y","oak-max-z"};
        for(boolean stage:new boolean[]{false,true}) {
            ArgumentBuilder<CommandSourceStack,?> end=argument(materialCoords[20],IntegerArgumentType.integer()).executes(c->safe(c,(ctx,session)->{
                var player=ctx.getSource().getPlayerOrException();var citizen=session.citizen(player,uuid(ctx,"actor-id"));
                String dimension=citizen.actor().dimension();int[] at=new int[21];for(int i=0;i<21;i++)at[i]=IntegerArgumentType.getInteger(ctx,materialCoords[i]);
                var ref=new dev.aivillages.core.kernel.Blueprint.Ref(1,StringArgumentType.getString(ctx,"blueprint-sha"));
                session.blueprintMaterials(player,citizen.actor().citizenId(),ref,IntegerArgumentType.getInteger(ctx,"rotation"),
                        new dev.aivillages.core.kernel.Contracts.FacilityRef(dimension,at[0],at[1],at[2]),
                        new dev.aivillages.core.kernel.Contracts.Cuboid(dimension,at[3],at[4],at[5],at[6],at[7],at[8]),
                        new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[9],at[10],at[11]),
                        new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[12],at[13],at[14]),
                        new dev.aivillages.core.kernel.Contracts.Cuboid(dimension,at[15],at[16],at[17],at[18],at[19],at[20]),stage)
                        .whenComplete((v,f)->tell(ctx,f==null?"mode="+(stage?"STAGE_MATERIALS":"PREFLIGHT")+" job="+v.job()+" accepted="+v.accepted()+" reason="+v.reason()+" report="+v.report():"Denied or unavailable blueprint request"));
                return 1;
            }));
            for(int i=19;i>=0;i--)end=argument(materialCoords[i],IntegerArgumentType.integer()).then(end);
            kernel.then(literal("blueprint-materials").then(literal(stage?"stage":"preflight").then(argument("actor-id",StringArgumentType.word())
                    .suggests(this::suggestCitizenIds).then(argument("blueprint-sha",StringArgumentType.word()).then(argument("rotation",IntegerArgumentType.integer(0,3)).then(end))))));
        }
        kernel.then(literal("blueprint-status").then(argument("job-id",StringArgumentType.word()).suggests((c,b)->suggestJobIds(c,b,false))
                .executes(c->safe(c,(ctx,session)->{
                    session.blueprintMaterialStatus(ctx.getSource().getPlayerOrException(),uuid(ctx,"job-id"))
                            .whenComplete((v,f)->tell(ctx,f==null?"blueprint-job="+v.job().id()+" state="+v.job().state()+" allocated="+v.allocated()+" currentlyAllocated="+v.currentlyAllocated()+" report="+v.report():"Denied or unavailable blueprint status"));return 1;
                }))));
        root.then(kernel);
    }

    private LiteralArgumentBuilder<CommandSourceStack> logisticsCommands() {
        var root = literal("logistics");
        root.then(literal("status").then(argument("job-id", StringArgumentType.word())
                .executes(c -> safe(c, (ctx, session) -> {
                    tell(ctx, session.logisticsStatus(ctx.getSource().getPlayerOrException(), uuid(ctx, "job-id")));
                    return 1;
                }))));
        for (var mode : dev.aivillages.core.kernel.LogisticsInvocation.Mode.values()) {
            var actor = argument("actor-id", StringArgumentType.word()).suggests(this::suggestCitizenIds);
            switch (mode) {
                case COME -> actor.executes(c -> logistics(c, mode, 600, null, null, null));
                case FOLLOW -> actor.then(argument("ticks", IntegerArgumentType.integer(1,1200))
                        .executes(c -> logistics(c, mode, IntegerArgumentType.getInteger(c,"ticks"), null, null, null)));
                case TRANSFER_EXISTING -> actor.then(argument("source-id", StringArgumentType.word())
                        .then(argument("destination-id", StringArgumentType.word()).then(logisticsItem(mode, true, true, false))));
                case HANDOFF -> actor.then(argument("recipient-id", StringArgumentType.word())
                        .then(logisticsItem(mode, false, false, true)).then(literal("from")
                                .then(argument("source-id", StringArgumentType.word()).then(logisticsItem(mode, true, false, true)))));
            }
            root.then(literal(mode.name().toLowerCase(Locale.ROOT).replace('_','-'))
                    .then(argument("proposal-id", StringArgumentType.word()).then(actor)));
        }
        return root;
    }

    private ArgumentBuilder<CommandSourceStack, ?> logisticsItem(dev.aivillages.core.kernel.LogisticsInvocation.Mode mode,
            boolean source, boolean destination, boolean recipient) {
        return argument("item", StringArgumentType.string()).then(argument("quantity", IntegerArgumentType.integer(1,64))
                .executes(c -> logistics(c, mode, 1200, source ? uuid(c,"source-id") : null,
                        destination ? uuid(c,"destination-id") : null, recipient ? uuid(c,"recipient-id") : null)));
    }

    private int logistics(CommandContext<CommandSourceStack> context, dev.aivillages.core.kernel.LogisticsInvocation.Mode mode,
            int ticks, UUID source, UUID destination, UUID recipient) throws CommandSyntaxException {
        return safe(context, (c, session) -> {
            var change = session.submitLogistics(c.getSource().getPlayerOrException(), uuid(c,"proposal-id"), mode,
                    uuid(c,"actor-id"), ticks, source, destination, recipient,
                    mode.movesOnly() ? null : StringArgumentType.getString(c,"item"),
                    mode.movesOnly() ? 1 : IntegerArgumentType.getInteger(c,"quantity"));
            tell(c, "Logistics admitted=" + change.accepted() + " job=" + (change.job() == null ? "-" : change.job().id())
                    + " reason=" + change.reason());
            return change.accepted() ? 1 : 0;
        });
    }

    private LiteralArgumentBuilder<CommandSourceStack> storageCommands() {
        var root = literal("storage");
        var register = literal("register");
        for (var type : StorageRegistration.Type.values()) {
            register.then(literal(type.name().toLowerCase(Locale.ROOT))
                    .then(argument("role", StringArgumentType.word()).then(argument("label", StringArgumentType.greedyString())
                            .executes(c -> safe(c, (ctx, session) -> {
                                var player = ctx.getSource().getPlayerOrException();
                                tell(ctx, session.storageRegistration().propose(player, type,
                                        StringArgumentType.getString(ctx, "label"), null, storageRole(ctx), false));
                                return 1;
                            })))));
        }
        register.then(literal("phrase").then(argument("request", StringArgumentType.greedyString())
                .executes(c -> safe(c, (ctx, session) -> {
                    var storage = session.storageRegistration();
                    String text = StringArgumentType.getString(ctx, "request");
                    if (text.length() > 160) throw new IllegalArgumentException("Storage request is too long");
                    var parsed = STORAGE_PHRASE.matcher(text);
                    if (!parsed.matches() || !parsed.group(1).equalsIgnoreCase(parsed.group(4)))
                        throw new IllegalArgumentException("Use: Register this chest as Ada's materials chest");
                    var player = ctx.getSource().getPlayerOrException();
                    var owner = session.storageCitizen(player, parsed.group(2));
                    var type = StorageRegistration.Type.valueOf(parsed.group(1).toUpperCase(Locale.ROOT));
                    var role = Role.valueOf(parsed.group(3).toUpperCase(Locale.ROOT));
                    tell(ctx, storage.propose(player, type, parsed.group(2) + "'s " + role.name().toLowerCase(Locale.ROOT)
                            + " " + parsed.group(4).toLowerCase(Locale.ROOT), owner, role, true));
                    return 1;
                }))));
        root.then(register);
        root.then(literal("confirm").then(argument("confirmation", StringArgumentType.word())
                .executes(c -> safe(c, (ctx, session) -> {
                    tell(ctx, session.storageRegistration().confirm(ctx.getSource().getPlayerOrException(),
                            uuid(ctx, "confirmation"), result -> tell(ctx, result)));
                    return 1;
                }))));
        root.then(literal("inspect").then(argument("storage-id", StringArgumentType.word())
                .executes(c -> safe(c, (ctx, session) -> {
                    tell(ctx, session.storageRegistration().inspect(ctx.getSource().getPlayerOrException(), uuid(ctx, "storage-id")));
                    return 1;
                }))));
        root.then(literal("rename").then(argument("storage-id", StringArgumentType.word())
                .then(argument("label", StringArgumentType.greedyString()).executes(c -> safe(c, (ctx, session) -> {
                    tell(ctx, session.storageRegistration().rename(ctx.getSource().getPlayerOrException(),
                            uuid(ctx, "storage-id"), StringArgumentType.getString(ctx, "label"), result -> tell(ctx, result)));
                    return 1;
                })))));
        root.then(literal("assign-default").then(storageAssignment(
                argument("storage-id", StringArgumentType.word()), true)));
        root.then(literal("assign-role").then(argument("storage-id", StringArgumentType.word())
                .then(storageAssignment(argument("role", StringArgumentType.word()), false))));
        root.then(storageSharing("share", false));
        root.then(storageSharing("revoke", true));
        return root;
    }

    private <T extends ArgumentBuilder<CommandSourceStack, T>> T storageAssignment(T command, boolean defaultRole) {
        command.then(literal("me").executes(c -> safe(c, (ctx, session) -> assignStorage(ctx, session,
                new Owner(OwnerKind.PLAYER, ctx.getSource().getPlayerOrException().getUUID()), defaultRole))));
        for (var kind : java.util.List.of(OwnerKind.CITIZEN, OwnerKind.ORGANIZATION)) {
            command.then(literal(kind.name().toLowerCase(Locale.ROOT)).then(argument("subject-id", StringArgumentType.word())
                    .executes(c -> safe(c, (ctx, session) -> assignStorage(ctx, session,
                            new Owner(kind, uuid(ctx, "subject-id")), defaultRole)))));
        }
        return command;
    }

    private int assignStorage(CommandContext<CommandSourceStack> context, KernelSession session, Owner beneficiary,
                              boolean defaultRole) throws CommandSyntaxException {
        tell(context, session.storageRegistration().assign(context.getSource().getPlayerOrException(),
                uuid(context, "storage-id"), beneficiary, defaultRole ? Role.DEFAULT : storageRole(context),
                result -> tell(context, result)));
        return 1;
    }

    private LiteralArgumentBuilder<CommandSourceStack> storageSharing(String command, boolean revoke) {
        var operation = argument("operation", StringArgumentType.word());
        operation.then(literal("public").executes(c -> safe(c, (ctx, session) ->
                shareStorage(ctx, session, new Owner(OwnerKind.PUBLIC, null), revoke))));
        for (var kind : java.util.List.of(OwnerKind.PLAYER, OwnerKind.CITIZEN, OwnerKind.ORGANIZATION)) {
            operation.then(literal(kind.name().toLowerCase(Locale.ROOT)).then(argument("subject-id", StringArgumentType.word())
                    .executes(c -> safe(c, (ctx, session) -> shareStorage(ctx, session,
                            new Owner(kind, uuid(ctx, "subject-id")), revoke)))));
        }
        return literal(command).then(argument("storage-id", StringArgumentType.word()).then(operation));
    }

    private int shareStorage(CommandContext<CommandSourceStack> context, KernelSession session, Owner subject,
                             boolean revoke) throws CommandSyntaxException {
        var permission = Permission.valueOf(StringArgumentType.getString(context, "operation").toUpperCase(Locale.ROOT));
        tell(context, session.storageRegistration().share(context.getSource().getPlayerOrException(),
                uuid(context, "storage-id"), subject, permission, revoke, result -> tell(context, result)));
        return 1;
    }

    private static Role storageRole(CommandContext<CommandSourceStack> context) {
        return Role.valueOf(StringArgumentType.getString(context, "role").toUpperCase(Locale.ROOT));
    }
    private CompletableFuture<Suggestions> suggestJobIds(CommandContext<CommandSourceStack> context,SuggestionsBuilder builder,boolean cancellable){
        var session=sessions.get();if(session==null)return builder.buildFuture();
        try{return UuidSuggestions.suggest(builder,session.queuedJobIds(context.getSource().getPlayerOrException(),cancellable));}
        catch(CommandSyntaxException|IllegalStateException|SecurityException unavailable){return builder.buildFuture();}
    }
    private CompletableFuture<Suggestions> suggestLearned(
            CommandContext<CommandSourceStack> context, SuggestionsBuilder builder) {
        var session = sessions.get();
        if (session == null) return builder.buildFuture();
        try {
            var player = context.getSource().getPlayerOrException();
            var actor = session.conversationActor(player, StringArgumentType.getString(context, "worker"));
            session.learnedChoices(player, actor).keySet().stream()
                    .filter(id -> id.startsWith(builder.getRemaining())).limit(32).forEach(builder::suggest);
        } catch (CommandSyntaxException | IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
            // An absent, ambiguous or foreign citizen has no completions.
        }
        return builder.buildFuture();
    }

    private CompletableFuture<Suggestions> suggestCitizenIds(
            CommandContext<CommandSourceStack> context, SuggestionsBuilder builder) {
        var session = sessions.get();
        if (session == null) return builder.buildFuture();
        try {
            return UuidSuggestions.suggest(builder,
                    session.citizenIds(context.getSource().getPlayerOrException()));
        } catch (CommandSyntaxException | IllegalStateException | SecurityException unavailable) {
            return builder.buildFuture();
        }
    }

    private CompletableFuture<Suggestions> suggestRunOrTicketIds(
            CommandContext<CommandSourceStack> context, SuggestionsBuilder builder,
            boolean cancellableOnly) {
        var session = sessions.get();
        if (session == null) return builder.buildFuture();
        try {
            return UuidSuggestions.suggest(builder,
                    session.runOrTicketIds(context.getSource().getPlayerOrException(), cancellableOnly));
        } catch (CommandSyntaxException | IllegalStateException | SecurityException unavailable) {
            return builder.buildFuture();
        }
    }

    private static String describe(BootstrapController.View view) {
        return KernelRunStatus.describe(view);
    }
    private static int placeTable(CommandContext<CommandSourceStack> context,KernelSession session,String[] names,
                                  boolean heldTable) throws CommandSyntaxException {
        int[] at=new int[names.length];for(int i=0;i<at.length;i++)at[i]=IntegerArgumentType.getInteger(context,names[i]);
        var player=context.getSource().getPlayerOrException();String dimension=player.level().dimension().identifier().toString();
        var result=session.placeTable(player,uuid(context,"actor-id"),
                new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[0],at[1],at[2]),
                new dev.aivillages.core.kernel.Contracts.FacilityRef(dimension,at[3],at[4],at[5]),heldTable);
        tell(context,"run="+result.id()+" accepted="+result.accepted()+(result.reason()==null?"":" reason="+result.reason()));
        return result.accepted()?1:0;
    }
    private static int composeAxes(CommandContext<CommandSourceStack> context,KernelSession session,String[] names,
                                   boolean useHeldSticks,boolean separateSticks) throws CommandSyntaxException {
        int[] at=new int[names.length];
        for(int i=0;i<names.length;i++)at[i]=IntegerArgumentType.getInteger(context,names[i]);
        var player=context.getSource().getPlayerOrException();
        String dimension=player.level().dimension().identifier().toString();
        var sticks=separateSticks?new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,
                IntegerArgumentType.getInteger(context,"stick-x"),IntegerArgumentType.getInteger(context,"stick-y"),
                IntegerArgumentType.getInteger(context,"stick-z")):null;
        var result=session.composeAxes(player,uuid(context,"actor-id"),IntegerArgumentType.getInteger(context,"amount"),
                new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[0],at[1],at[2]),
                new dev.aivillages.core.kernel.Contracts.ContainerRef(dimension,at[3],at[4],at[5]),
                new dev.aivillages.core.kernel.Contracts.FacilityRef(dimension,at[6],at[7],at[8]),
                new dev.aivillages.core.kernel.Contracts.Cuboid(dimension,at[9],at[10],at[11],at[12],at[13],at[14]),useHeldSticks,sticks);
        tell(context,"job="+result.id()+" accepted="+result.accepted()+(result.reason()==null?"":" reason="+result.reason()));
        return result.accepted()?1:0;
    }
    private static UUID uuid(CommandContext<CommandSourceStack> context, String name) {
        try { return UUID.fromString(StringArgumentType.getString(context, name)); }
        catch (IllegalArgumentException bad) { throw new IllegalArgumentException("Invalid " + name); }
    }
    private int safe(CommandContext<CommandSourceStack> context, Action action)
            throws CommandSyntaxException {
        var session = sessions.get();
        if (session == null) {
            context.getSource().sendFailure(Component.literal("Kernel unavailable"));
            return 0;
        }
        try { return action.run(context, session); }
        catch (IllegalArgumentException | IllegalStateException | SecurityException denied) {
            context.getSource().sendFailure(Component.literal(denied.getMessage()));
            return 0;
        }
    }
    private static void tell(CommandContext<CommandSourceStack> context, String text) {
        context.getSource().sendSuccess(() -> Component.literal(text), false);
    }
}
