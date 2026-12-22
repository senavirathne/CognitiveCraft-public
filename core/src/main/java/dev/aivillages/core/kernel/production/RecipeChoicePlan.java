package dev.aivillages.core.kernel.production;

import java.util.*;
import dev.aivillages.core.kernel.*;
import static dev.aivillages.core.kernel.Contracts.*;

/** Read-only construction/lease-key proposal. Jobs alone may publish or grant it. */
public record RecipeChoicePlan(UUID root,long revision,ValidatedRequest request,RecipeChoice choice,List<StockProposal> stock,RecipeSources sources) {
    public RecipeChoicePlan(UUID root,long revision,ValidatedRequest request,RecipeChoice choice,List<StockProposal> stock){this(root,revision,request,choice,stock,RecipeSources.single(request));}
    public record StockProposal(ContainerRef source,int slot,RecipeChoice.ItemKey item,long units,String proposedKey) {
        public StockProposal {Objects.requireNonNull(source);Objects.requireNonNull(item);if(slot<0 || units<1 || proposedKey==null || proposedKey.isBlank())throw new IllegalArgumentException("Stock proposal");}
    }
    public RecipeChoicePlan {
        Objects.requireNonNull(root);Objects.requireNonNull(request);Objects.requireNonNull(choice);stock=List.copyOf(stock);
        if(revision<0 || !request.request().capability().equals(choice.capability())
                || !(request.request().arguments().get("amount") instanceof IntValue amount) || amount.value()!=choice.demand())
            throw new IllegalArgumentException("Immutable root request and choice must agree");
        if(!(request.request().arguments().get("actor") instanceof ActorValue actor)
                || !(request.request().arguments().get("destination") instanceof ContainerValue destination)
                || !actor.value().dimension().equals(destination.value().dimension())
                || choice.batches().stream().flatMap(b->b.bindings().stream()).anyMatch(b->!b.dimension().equals(actor.value().dimension())))
            throw new IllegalArgumentException("Bound native actor/source/destination dimensions required");
        Objects.requireNonNull(sources);sources.validate(request);var expected=proposals(request,choice,sources);
        if(choice.facility()!=null && (!(request.request().arguments().get(InstalledCraft.CHOICE.equals(choice.capability())?"worksite":"table") instanceof FacilityValue table)
                || !table.value().equals(choice.facility().reference())))throw new IllegalArgumentException("Selected facility differs from the admitted request");
        if(InstalledCraft.CHOICE.equals(choice.capability())) {
            var order=InstalledCraft.order(request.request());
            if(order==null || !order.equals(InstalledCraft.Order.of(choice,order.second())))
                throw new IllegalArgumentException("Installed selection changed");
        }
        if(!expected.equals(stock))throw new IllegalArgumentException("Stock proposal must derive from the selected grid");
    }
    public static RecipeChoicePlan propose(UUID root,long revision,ValidatedRequest request,RecipeChoice choice) {
        return propose(root,revision,request,choice,RecipeSources.single(request));
    }
    public static RecipeChoicePlan propose(UUID root,long revision,ValidatedRequest request,RecipeChoice choice,RecipeSources sources) {
        sources.validate(request);return new RecipeChoicePlan(root,revision,request,choice,proposals(request,choice,sources),sources);
    }
    private static List<StockProposal> proposals(ValidatedRequest request,RecipeChoice choice,RecipeSources sources) {
        record Key(ContainerRef source,int slot,RecipeChoice.ItemKey item){}
        var counts=new LinkedHashMap<Key,Long>();
        for(var batch:choice.batches())for(var b:batch.bindings()) {
            if(!sources.allows(b))throw new IllegalArgumentException("Unapproved alternative source or actor custody");
            if(b.heldBy()!=null)continue;
            counts.merge(new Key(b.source(),b.sourceSlot(),b.item()),1L,Math::addExact);
        }
        return counts.entrySet().stream().map(e->{var k=e.getKey();String key="choice-stock:2:"+request.context().scope().worldId()+":"+
                StrictJson.canonical(RecipeChoice.container(k.source()))+":"+k.slot()+":"+k.item().id()+":"+k.item().componentDigest();
            return new StockProposal(k.source(),k.slot(),k.item(),e.getValue(),key);}).toList();
    }
    public String choiceDigest(){return choice.digest();}
}
