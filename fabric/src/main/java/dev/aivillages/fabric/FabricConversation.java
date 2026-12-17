package dev.aivillages.fabric;

import dev.aivillages.core.kernel.Contracts.ActorRef;
import dev.aivillages.core.kernel.Contracts.TrustedContext;
import dev.aivillages.core.kernel.Jobs;
import dev.aivillages.core.kernel.LanguageRequests;
import dev.aivillages.core.kernel.LogisticsInvocation;
import dev.aivillages.core.kernel.interaction.CandidateValidator;
import dev.aivillages.core.kernel.interaction.ConversationContext;
import dev.aivillages.core.kernel.interaction.IntentParser;
import dev.aivillages.core.kernel.interaction.ResponseFacts;
import dev.aivillages.core.kernel.interaction.ResponseTemplates;
import dev.aivillages.core.kernel.interaction.contract.InteractionWire;
import dev.aivillages.core.kernel.storage.StorageRegistry.Owner;
import dev.aivillages.core.kernel.storage.StorageRegistry.OwnerKind;
import dev.aivillages.core.kernel.storage.StorageRegistry.Permission;
import dev.aivillages.core.kernel.storage.StorageRegistry.Role;
import dev.aivillages.fabric.storage.StorageRegistration;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;

import java.time.Clock;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** Binds validated C text to existing A and D operations on the Minecraft server thread. */
final class FabricConversation {
    private final KernelSession session;
    private final Clock clock;
    private final ConversationContext context = new ConversationContext();
    private final IntentParser parser = new IntentParser();
    private final Map<UUID,ServerPlayer> connections = new HashMap<>();
    private final Map<ConversationContext.SessionKey,Confirmation> confirmations = new HashMap<>();
    private final Map<ConversationContext.SessionKey,QuestionView> questions = new HashMap<>();
    private PendingLookup pending;
    private long sequence;

    private record Ingress(ServerPlayer player, TrustedContext owner, ActorRef actor, long generation,
                           ConversationContext.SessionKey key) {}
    private record Recipient(ActorRef actor, long generation) {}
    private record Confirmation(Ingress ingress, UUID token, long expires, Supplier<String> apply) {}
    private record QuestionView(UUID root, UUID id, long revision, long generation) {
        CandidateValidator.Question correlation() { return new CandidateValidator.Question(id, revision); }
    }
    private record PendingLookup(Ingress ingress, List<StorageRegistration.ConversationQuery> targets,
                                 List<StorageRegistration.ConversationEndpoint> resolved,
                                 Consumer<List<StorageRegistration.ConversationEndpoint>> callback) {}

    FabricConversation(KernelSession session, Clock clock) {
        this.session = session;
        this.clock = clock;
    }

    String message(ServerPlayer player, TrustedContext owner, ActorRef actor, String text) {
        if (!ConversationContext.validUtterance(text)) return "Enter a bounded plain-text message.";
        var key = new ConversationContext.SessionKey(owner.scope().worldId(), owner.principal().id(), actor.citizenId());
        var ingress = new Ingress(player, owner, actor, session.conversationGeneration(player, actor), key);
        if (!current(ingress)) return "Citizen unavailable in your scope.";
        var previous = connections.get(player.getUUID());
        if (previous != null && previous != player) invalidate(owner.scope().worldId(), player.getUUID());
        if (!connections.containsKey(player.getUUID()) && connections.size() >= ConversationContext.MAX_SESSIONS)
            return "Conversation capacity reached. Try again.";
        connections.put(player.getUUID(), player);
        if (pending != null && pending.ingress().key().equals(key)) pending = null;
        var normalized = text.strip();
        if (normalized.matches("(?iu)confirm [a-f0-9-]{36}"))
            return confirm(ingress, UUID.fromString(normalized.substring("confirm ".length())));
        confirmations.remove(key);
        if (normalized.startsWith("/")) return "Choose a supported dialogue action.";

        long now = clock.millis();
        var prior = context.snapshot(key, now);
        var shown = prior.turns().isEmpty() ? null : questions.get(key);
        var correlation = shown == null ? null : shown.correlation();
        var transport = new CandidateValidator.Transport(key, UUID.randomUUID(), ++sequence, text, null, correlation);
        StorageRegistration.ConversationSelection selection = null;
        if (IntentParser.requiresSelection(transport)) {
            try { selection = session.storageRegistration().conversationSelection(player); }
            catch (IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
                return "Select a supported chest or barrel within reach.";
            }
            transport = new CandidateValidator.Transport(key, transport.messageId(), transport.sequence(), text,
                    new CandidateValidator.Selection(selection.id(), selection.containerType()), correlation);
        }
        var result = parser.parse(transport, context, now);
        if (result instanceof CandidateValidator.Clarify clarify) return switch (clarify.code()) {
            case QUESTION_REQUIRED -> "Ask status to display the current question.";
            case MISSING_SELECTION -> "Select a supported chest or barrel within reach.";
            case UNSUPPORTED -> "UNSUPPORTED_EFFECT. Choose a supported action or registered storage.";
            default -> "Clarify the requested action or target.";
        };
        var body = ((CandidateValidator.Candidate) result).intent().body();
        var kind = ((CandidateValidator.Candidate) result).intent().kind();
        if (kind == InteractionWire.Kind.PlayerReplyIntent) return reply(ingress, shown, (String) body.get("reply"));
        var action = (String) body.get("action");
        var targetActor = object(body.get("actor"));
        if (!Set.of("REGISTER_STORAGE","ASSIGN_STORAGE").contains(action)
                && "NAMED".equals(targetActor.get("kind"))
                && !session.conversationActor(player, (String) targetActor.get("label")).equals(actor))
            return "Choose one addressed citizen.";
        return switch (action) {
            case "CHAT" -> chat(ingress, text, prior);
            case "FORGET" -> {
                questions.remove(key);
                yield "Conversation forgotten.";
            }
            case "STATUS" -> status(ingress);
            case "STOP" -> cancel(ingress);
            case "COME" -> submit(ingress, LogisticsInvocation.Mode.COME, null, null, null, null, 1);
            case "FOLLOW" -> submit(ingress, LogisticsInvocation.Mode.FOLLOW, null, null, null, null, 1);
            case "GO_NAMED" -> find(ingress, selection, List.of(object(body.get("destination"))), List.of(Permission.INSPECT),
                    stone(), false, targets -> send(ingress, submit(ingress, LogisticsInvocation.Mode.COME,
                            null, targets.getFirst().storage(), null, null, 1)));
            case "DELIVER" -> deliver(ingress, body, selection);
            case "REGISTER_STORAGE" -> register(ingress, body, selection);
            case "RENAME_STORAGE", "ASSIGN_STORAGE", "SET_STORAGE_ACCESS" -> edit(ingress, body, selection);
            default -> "UNSUPPORTED_EFFECT. Choose a supported action.";
        };
    }

    private String chat(Ingress in, String text, ConversationContext.View prior) {
        var ask = text.strip().toLowerCase(Locale.ROOT);
        if (ask.equals("what have you learned?") || ask.equals("what have you learned"))
            return session.learned(in.player(), in.actor(), "");
        if (ask.startsWith("please ")) ask = ask.substring(7);
        if (ask.startsWith("use ")) return session.learned(in.player(), in.actor(), ask.substring(4));
        var production = LanguageRequests.storageProduction(text);
        if (production.isPresent()) {
            var request = production.get();
            var recipe = dev.aivillages.core.kernel.RecipeProduction.of(request.capability());
            return find(in, null, List.of(request.source(), request.destination()), List.of(Permission.WITHDRAW, Permission.DEPOSIT),
                    List.of(item(recipe.input().id()), item(recipe.output().id())), false, targets -> {
                        var source = targets.get(0);
                        var destination = targets.get(1);
                        var admitted = session.queueConversationProduction(in.player(), in.actor(), request, source.binding(), destination.binding());
                        send(in, "Conversation production admitted=" + admitted.accepted() + " root=" + admitted.id()
                                + " reason=" + admitted.reason());
                    });
        }
        if (text.strip().matches("(?isu)(?:please )?(?:make|craft|brew|smelt|build|harvest|gather|forge|enchant)\\b.*"))
            return "NO_SUPPORTED_PRODUCTION_PATH. Choose a supported production goal.";
        var facts = ResponseFacts.smallTalk("en");
        return prior.turns().isEmpty() ? ResponseTemplates.fallback(facts) : ResponseTemplates.choices(facts).get(1);
    }

    private String register(Ingress in, Map<String,Object> body, StorageRegistration.ConversationSelection selection) {
        if (selection == null) return "Select a supported chest or barrel within reach.";
        var owner = object(body.get("actor"));
        var beneficiary = "NAMED".equals(owner.get("kind"))
                ? session.storageCitizen(in.player(), (String) owner.get("label")) : null;
        var role = body.get("role") == null ? Role.DEFAULT : Role.valueOf((String) body.get("role"));
        var type = StorageRegistration.Type.valueOf(selection.containerType());
        var storage = session.storageRegistration();
        var proposed = storage.offerRegistration(in.player(), type, (String) body.get("label"), beneficiary, role, beneficiary != null);
        if (!saveConfirmation(in, proposed.id(), () -> storage.confirm(in.player(), proposed.id(), reply -> send(in, reply))))
            return "Conversation confirmation capacity reached.";
        return proposed.text() + " or reply confirm " + proposed.id();
    }

    private String edit(Ingress in, Map<String,Object> body, StorageRegistration.ConversationSelection selection) {
        return find(in, selection, List.of(object(body.get("source"))), List.of(Permission.INSPECT), stone(), true, targets -> {
            var target = targets.getFirst();
            var storage = session.storageRegistration();
            Consumer<String> result = reply -> send(in, reply);
            String action = (String) body.get("action");
            switch (action) {
                case "ASSIGN_STORAGE" -> {
                    var actor = object(body.get("actor"));
                    var beneficiary = "NAMED".equals(actor.get("kind"))
                            ? session.storageCitizen(in.player(), (String) actor.get("label"))
                            : new Owner(OwnerKind.CITIZEN, in.actor().citizenId());
                    var role = Role.valueOf((String) body.get("role"));
                    offer(in, "Assign [" + target.record().label() + "] as " + role + " storage", () -> {
                        fresh(in, target, Permission.INSPECT, stone(), true);
                        return storage.assign(in.player(), target.storage(), beneficiary, role, result);
                    });
                }
                case "RENAME_STORAGE" -> {
                    String name = dev.aivillages.core.kernel.storage.StorageRegistry.label((String) body.get("label"));
                    offer(in, "Rename [" + target.record().label() + "] to [" + name + "]", () -> {
                        fresh(in, target, Permission.INSPECT, stone(), true);
                        return storage.rename(in.player(), target.storage(), name, result);
                    });
                }
                case "SET_STORAGE_ACCESS" -> {
                    var permissions = switch ((String) body.get("requested_access")) {
                        case "PRIVATE" -> Set.<Permission>of();
                        case "PUBLIC_DEPOSIT" -> Set.of(Permission.DEPOSIT);
                        case "PUBLIC_INSPECT_DEPOSIT" -> Set.of(Permission.INSPECT, Permission.DEPOSIT);
                        case "PUBLIC_INSPECT_DEPOSIT_WITHDRAW" -> Set.of(Permission.INSPECT, Permission.DEPOSIT, Permission.WITHDRAW);
                        default -> throw new IllegalArgumentException("Choose an explicit access policy.");
                    };
                    offer(in, "Change public access for [" + target.record().label() + "] to " + permissions.stream().sorted().toList(), () -> {
                        fresh(in, target, Permission.INSPECT, stone(), true);
                        return storage.publicAccess(in.player(), target.storage(), permissions, result);
                    });
                }
                default -> throw new IllegalArgumentException("Choose a supported storage operation.");
            }
        });
    }

    private String deliver(Ingress in, Map<String,Object> body, StorageRegistration.ConversationSelection selection) {
        var items = (List<?>) body.get("items");
        if (items.size() != 1) return "Choose one exact installed item and quantity.";
        var counted = object(items.getFirst());
        var item = item((String) counted.get("item_text"));
        String id = net.minecraft.core.registries.BuiltInRegistries.ITEM.getKey(item.getItem()).toString();
        int amount = Math.toIntExact((Long) counted.get("quantity"));
        var source = object(body.get("source"));
        var destination = object(body.get("destination"));
        boolean stock = "STORAGE".equals(source.get("kind"));
        boolean handoff = "CITIZEN".equals(destination.get("kind"));
        if (!stock && (!"ADDRESSED".equals(object(source.get("selector")).get("kind")) || !handoff))
            return "Choose the carrier or an authorized storage source.";
        var target = handoff ? session.conversationRecipient(in.player(), in.actor(), object(destination.get("selector"))) : null;
        var recipient = target == null ? null : new Recipient(target, session.conversationGeneration(in.player(), target));
        var mode = handoff ? LogisticsInvocation.Mode.HANDOFF : LogisticsInvocation.Mode.TRANSFER_EXISTING;
        if (!stock)
            return submit(in, mode, null, null, recipient, id, amount);
        var endpoints = handoff ? List.of(source) : List.of(source, destination);
        var permissions = handoff ? List.of(Permission.WITHDRAW) : List.of(Permission.WITHDRAW, Permission.DEPOSIT);
        return find(in, selection, endpoints, permissions, item, false, targets -> send(in,
                submit(in, mode, targets.getFirst().storage(), handoff ? null : targets.get(1).storage(), recipient, id, amount)));
    }

    private String submit(Ingress in, LogisticsInvocation.Mode mode, UUID source, UUID destination, Recipient recipient,
                          String item, int count) {
        if (recipient != null && !session.conversationCurrent(in.player(), in.owner(), recipient.actor(), recipient.generation()))
            return "Choose a current authorized recipient.";
        var change = session.submitLogistics(in.player(), UUID.randomUUID(), mode, in.actor().citizenId(),
                mode == LogisticsInvocation.Mode.COME ? 600 : 1200, source, destination,
                recipient == null ? null : recipient.actor().citizenId(), item, count);
        return "Conversation logistics admitted=" + change.accepted() + " root="
                + (change.job() == null ? "-" : change.job().id()) + " reason=" + change.reason();
    }

    private String find(Ingress in, StorageRegistration.ConversationSelection selection, List<Map<String,Object>> endpoints,
                        List<Permission> permissions, ItemStack item, boolean admin,
                        Consumer<List<StorageRegistration.ConversationEndpoint>> callback) {
        return find(in, selection, endpoints, permissions, java.util.Collections.nCopies(endpoints.size(), item), admin, callback);
    }

    private String find(Ingress in, StorageRegistration.ConversationSelection selection, List<Map<String,Object>> endpoints,
                        List<Permission> permissions, List<ItemStack> probes, boolean admin,
                        Consumer<List<StorageRegistration.ConversationEndpoint>> callback) {
        if (pending != null) return "A storage lookup is in progress. Try again.";
        var storage = session.storageRegistration();
        var carrier = session.conversationVillager(in.player(), in.actor());
        var lookups = new ArrayList<StorageRegistration.ConversationQuery>();
        for (int i = 0; i < endpoints.size(); i++)
            lookups.add(storage.conversationQuery(in.player(), carrier, in.actor().citizenId(), endpoints.get(i),
                    permissions.get(i), probes.get(i), admin, selection, name -> session.conversationActor(in.player(), name).citizenId()));
        pending = new PendingLookup(in, List.copyOf(lookups), new ArrayList<>(), outcomes -> {
            for (int i = 0; i < outcomes.size(); i++) fresh(in, outcomes.get(i), permissions.get(i), probes.get(i), admin);
            callback.accept(outcomes);
        });
        return "Checking authorized storage.";
    }

    private void fresh(Ingress in, StorageRegistration.ConversationEndpoint endpoint, Permission permission,
                       ItemStack item, boolean admin) {
        session.storageRegistration().requireCurrent(in.player(), session.conversationVillager(in.player(), in.actor()),
                in.actor().citizenId(), endpoint, permission, item, admin);
    }

    private void offer(Ingress in, String description, Supplier<String> action) {
        var token = UUID.randomUUID();
        if (saveConfirmation(in, token, action)) send(in, description + ". Reply confirm " + token);
        else send(in, "Conversation confirmation capacity reached.");
    }

    private boolean saveConfirmation(Ingress in, UUID token, Supplier<String> action) {
        if (!confirmations.containsKey(in.key()) && confirmations.size() >= ConversationContext.MAX_SESSIONS) return false;
        confirmations.put(in.key(), new Confirmation(in, token, in.player().level().getGameTime() + 40, action));
        return true;
    }

    private String confirm(Ingress in, UUID token) {
        var offer = confirmations.get(in.key());
        if (offer == null || !offer.ingress().equals(in) || !offer.token().equals(token)) return "Confirmation unavailable.";
        confirmations.remove(in.key());
        return in.player().level().getGameTime() >= offer.expires() ? "Confirmation expired. Select again." : offer.apply().get();
    }

    private String status(Ingress in) {
        var job = session.conversationJob(in.player(), in.actor());
        if (job == null) return "No current activity for this citizen.";
        if (job.waitingForAssistance()) {
            var question = question(in, job);
            String display = session.assistance(in.player(), job.id());
            if (question != null && display.startsWith("Assistance WAITING_FOR_PLAYER")
                    && (questions.containsKey(in.key()) || questions.size() < ConversationContext.MAX_SESSIONS))
                questions.put(in.key(), question);
            return display;
        }
        if (LogisticsInvocation.of(job.request().request()) != null) return session.logisticsStatus(in.player(), job.id());
        return "Activity root=" + job.id() + " state=" + job.state() + " fulfilled=" + job.fulfilled();
    }

    private String cancel(Ingress in) {
        var job = session.conversationJob(in.player(), in.actor());
        if (job == null || job.state().terminal()) return "No current activity to stop.";
        var change = session.cancelQueuedJob(in.player(), job.id());
        questions.remove(in.key());
        return "Conversation cancellation requested=" + change.accepted() + " root=" + job.id();
    }

    private QuestionView question(Ingress in, Jobs.Job job) {
        if (job == null || !job.waitingForAssistance() || !job.origin().equals(in.owner())) return null;
        var dialogue = job.assistance().dialogue();
        return dialogue.needsOwnerRevalidation() ? null :
                new QuestionView(job.id(), dialogue.questionId(), dialogue.dialogueRevision(), job.generation());
    }

    private String reply(Ingress in, QuestionView addressed, String answer) {
        if (addressed == null || !addressed.equals(questions.get(in.key()))
                || !addressed.equals(question(in, session.queuedJob(in.player(), addressed.root()))))
            return "Question unavailable. Ask status.";
        return switch (answer) {
            case "CHECK_AGAIN" -> session.assistanceReply(in.player(), addressed.root(), addressed.id(), addressed.revision());
            case "CANCEL" -> cancel(in);
            case "HELP" -> status(in);
            default -> "Keep the original activity or cancel it explicitly before requesting a different goal.";
        };
    }

    void tick() {
        for (var player : List.copyOf(connections.values())) {
            if (player.hasDisconnected() || player.isRemoved())
                invalidate(session.conversationWorld(), player.getUUID());
        }
        confirmations.values().removeIf(offer -> !current(offer.ingress())
                || offer.ingress().player().level().getGameTime() >= offer.expires());
        var active = pending;
        if (active == null) return;
        if (!current(active.ingress())) { pending = null; return; }
        try {
            var endpoint = active.targets().get(active.resolved().size()).step();
            if (endpoint == null) return;
            active.resolved().add(endpoint);
            if (active.resolved().size() == active.targets().size()) {
                pending = null;
                active.callback().accept(List.copyOf(active.resolved()));
            }
        } catch (IllegalArgumentException | IllegalStateException | SecurityException unavailable) {
            pending = null;
            send(active.ingress(), "Conversation refused. " + unavailable.getMessage());
        }
    }

    private void invalidate(UUID world, UUID principal) {
        connections.remove(principal);
        context.logout(world, principal);
        confirmations.keySet().removeIf(key -> key.principal().equals(principal));
        questions.keySet().removeIf(key -> key.principal().equals(principal));
        if (pending != null && pending.ingress().key().principal().equals(principal)) pending = null;
    }

    private boolean current(Ingress in) { return session.conversationCurrent(in.player(), in.owner(), in.actor(), in.generation()); }
    private void send(Ingress in, String message) { if (current(in)) in.player().sendSystemMessage(Component.literal(message)); }
    private static ItemStack stone() { return new ItemStack(Items.STONE); }

    private static ItemStack item(String text) {
        String key = switch (text.strip().toLowerCase(Locale.ROOT)) {
            case "oak log", "oak logs", "logs" -> "minecraft:oak_log";
            case "oak plank", "oak planks" -> "minecraft:oak_planks";
            case "stick", "sticks" -> "minecraft:stick";
            default -> text.strip().toLowerCase(Locale.ROOT);
        };
        if (!key.matches("[a-z0-9_.-]+:[a-z0-9_/.-]{1,96}")) throw new IllegalArgumentException("Choose an exact installed item.");
        var stack = new ItemStack(net.minecraft.core.registries.BuiltInRegistries.ITEM.getValue(net.minecraft.resources.Identifier.parse(key)));
        if (stack.isEmpty()) throw new IllegalArgumentException("Choose an exact installed item.");
        return stack;
    }

    @SuppressWarnings("unchecked")
    private static Map<String,Object> object(Object value) { return (Map<String,Object>) value; }
}
