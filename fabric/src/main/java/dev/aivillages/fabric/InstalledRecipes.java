package dev.aivillages.fabric;

import com.mojang.serialization.JsonOps;
import dev.aivillages.core.kernel.*;
import dev.aivillages.core.kernel.production.*;
import java.util.*;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.RegistryOps;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.item.*;
import net.minecraft.world.item.crafting.*;

import static dev.aivillages.core.kernel.Contracts.*;
import static dev.aivillages.core.kernel.Outcomes.Reason;
import static dev.aivillages.fabric.FabricConcreteRecipeChoices.itemKey;
import static dev.aivillages.fabric.FabricRecipeTransactions.plain;

/** Native recipe discovery. All registry, component and inventory reads stay on the game thread. */
final class InstalledRecipes {
    private InstalledRecipes() {}
    private record Cell(int index,Ingredient ingredient) {}
    private record Slot(ContainerRef address,int slot,ItemStack value) {}

    static long stock(net.minecraft.world.Container container,ResourceDelivery.ItemIdentity output) {
        long count=0;
        for(int i=0;i<container.getContainerSize();i++) {
            var item=container.getItem(i);
            if(!item.isEmpty() && BuiltInRegistries.ITEM.getKey(item.getItem()).toString().equals(output.id())
                    && plain(item,item.getItem()))count+=item.getCount();
        }
        return count;
    }

    static boolean ordinary(Recipe<?> recipe) {
        return (recipe.getClass()==ShapedRecipe.class || recipe.getClass()==ShapelessRecipe.class)
                && !recipe.isSpecial() && !recipe.placementInfo().isImpossibleToPlace();
    }

    /** Every writer uses an installed recipe's checked output. Tags only filter candidate bindings. */
    static ItemStack assemble(ServerLevel level,CraftingRecipe recipe,CraftingInput input,int gridSize) {
        if (!ordinary(recipe) || !recipe.matches(input,level)) return ItemStack.EMPTY;
        var output=recipe.assemble(input);
        var remainders=recipe.getRemainingItems(input);
        if (!plain(output,output.getItem()) || output.getCount()>Math.min(64,output.getMaxStackSize())
                || remainders.size()>gridSize || remainders.stream().anyMatch(s -> !s.isEmpty()))
            return ItemStack.EMPTY;
        return output;
    }

    static String semantic(ServerLevel level,String id,CraftingRecipe recipe,int width) {
        var ops=RegistryOps.create(JsonOps.INSTANCE,level.registryAccess());
        var json=Recipe.DIRECT_CODEC.encodeStart(ops,recipe).getOrThrow();
        var expanded=new ArrayList<List<String>>();
        for (var ingredient:recipe.placementInfo().ingredients()) {
            var values=ingredient.items().limit(1025).map(i -> i.unwrapKey().orElseThrow().identifier().toString()).sorted().toList();
            if (values.isEmpty() || values.size()>1024) throw refuse(Reason.UNSUPPORTED_PRIMITIVE);
            expanded.add(values);
        }
        return RecipeTransaction.fingerprint(StrictJson.canonical(Map.of("key",id,"size",(long)width,
                "recipe",RecipeChoice.canonicalComponents(json.toString()),"ingredients",expanded)));
    }

    private static List<Cell> cells(CraftingRecipe recipe,int width) {
        var cells=new ArrayList<Cell>();
        if (recipe instanceof ShapedRecipe shaped) {
            if (shaped.getWidth()>width || shaped.getHeight()>width) return List.of();
            var ingredients=shaped.getIngredients();
            for (int i=0;i<ingredients.size();i++) if (ingredients.get(i).isPresent())
                cells.add(new Cell(i/shaped.getWidth()*width+i%shaped.getWidth(),ingredients.get(i).orElseThrow()));
        } else {
            for (var ingredient:recipe.placementInfo().ingredients()) cells.add(new Cell(cells.size(),ingredient));
        }
        return cells.size()>width*width ? List.of() : cells;
    }

    /** Capacity-constrained bipartite matching, including overlaps between a tag and an exact item.
     * A displaced assignment can move to another slot. Each slot is visited at most once per augmentation. */
    private static boolean assign(int unit,List<Cell> cells,List<Slot> slots,int[] owners,int[] sizes,boolean[] visited) {
        var ingredient=cells.get(unit%cells.size()).ingredient();
        for (int i=0;i<slots.size();i++) {
            var stack=slots.get(i).value();
            if (visited[i] || !ingredient.test(stack)) continue;
            visited[i]=true;
            if (sizes[i]<stack.getCount()) {
                sizes[i]++;
                owners[unit]=i;
                return true;
            }
            for (int other=0;other<owners.length;other++) {
                if (owners[other]==i && assign(other,cells,slots,owners,sizes,visited)) {
                    owners[unit]=i;
                    return true;
                }
            }
        }
        return false;
    }

    private static List<RecipeChoice.Batch> bind(ServerLevel level,int width,List<Cell> cells,int count,List<Slot> slots) {
        int[] owners=new int[cells.size()*count], sizes=new int[slots.size()];
        Arrays.fill(owners,-1);
        for(int i=0;i<owners.length;i++)
            if(!assign(i,cells,slots,owners,sizes,new boolean[slots.size()]))return List.of();
        Arrays.fill(sizes,0);
        var batches=new ArrayList<RecipeChoice.Batch>();
        for(int n=0;n<count;n++) {
            var bindings=new ArrayList<RecipeChoice.Binding>();
            var grid=new ArrayList<>(Collections.nCopies(width*width,RecipeChoice.ItemKey.EMPTY));
            for(int i=0;i<cells.size();i++) {
                int owner=owners[n*cells.size()+i];
                var slot=slots.get(owner);
                int pos=cells.get(i).index();
                var key=itemKey(level,slot.value());
                grid.set(pos,key);
                bindings.add(new RecipeChoice.Binding(pos,slot.address(),slot.slot(),
                        slot.value().getCount()-sizes[owner]++,key));
            }
            batches.add(new RecipeChoice.Batch(grid,bindings));
        }
        return List.copyOf(batches);
    }

    static RecipeChoice discover(ServerLevel level,ResourceDelivery.ItemIdentity output,long demand,
                                 Map<ContainerRef,List<ItemStack>> sources,RecipeChoice.FacilityBinding table) {
        if(!level.getServer().isSameThread())throw new IllegalStateException("Server recipe thread");
        var manager=level.getServer().getRecipeManager();
        var recipes=manager.getRecipes();
        if(recipes.size()>16384)throw refuse(Reason.BUDGET_EXHAUSTED);
        var slots=new ArrayList<Slot>();
        for(var address:new RecipeSources(List.copyOf(sources.keySet())).containers()) {
            var values=sources.get(address);
            for(int i=0;i<values.size();i++) {
                var stack=values.get(i);
                if(!stack.isEmpty() && stack.getCount()<=Math.min(64,stack.getMaxStackSize()) && plain(stack,stack.getItem()))
                    slots.add(new Slot(address,i,stack));
            }
        }
        // Only these two final vanilla implementations have a fixed output independent of
        // grid contents. Their preview is a filter. No preview stack can enter custody.
        int width=table==null ? 2 : 3;
        var preview=CraftingInput.of(1,1,List.of(ItemStack.EMPTY));
        var candidates=recipes.stream().filter(h -> ordinary(h.value())).filter(h -> {
            var result=((CraftingRecipe)h.value()).assemble(preview);
            return !result.isEmpty() && BuiltInRegistries.ITEM.getKey(result.getItem()).toString().equals(output.id());
        }).sorted(Comparator.comparing(h -> h.id().identifier().toString())).toList();
        if(candidates.size()>128)throw refuse(Reason.BUDGET_EXHAUSTED);
        Reason blocked=Reason.UNSUPPORTED_PRIMITIVE;
        for(var holder:candidates) {
            var recipe=(CraftingRecipe)holder.value();
            var cells=cells(recipe,width);
            if(cells.isEmpty()) { if(table==null)blocked=Reason.FACILITY_MISSING; continue; }
            var expected=recipe.assemble(preview);
            if(!plain(expected,expected.getItem()) || expected.getCount()>expected.getMaxStackSize())continue;
            int count=Math.toIntExact((demand+expected.getCount()-1)/expected.getCount());
            if(count<1 || count>InstalledCraft.MAX_BATCHES) {blocked=Reason.BUDGET_EXHAUSTED;continue;}
            var batches=bind(level,width,cells,count,slots);
            if(batches.isEmpty()) {blocked=Reason.RESOURCE_MISSING;continue;}
            boolean verified=true;
            for(var batch:batches) {
                var items=new ArrayList<>(Collections.nCopies(width*width,ItemStack.EMPTY));
                for(var b:batch.bindings()) items.set(b.gridSlot(),sources.get(b.source()).get(b.sourceSlot()).copyWithCount(1));
                var input=CraftingInput.of(width,width,items);
                var actual=assemble(level,recipe,input,width*width);
                if(actual.isEmpty() || !ItemStack.matches(actual,expected)
                        || manager.getRecipeFor(RecipeType.CRAFTING,input,level).filter(r -> r.id().equals(holder.id())).isEmpty()) {
                    verified=false;
                    break;
                }
            }
            if(!verified) {blocked=Reason.UNSUPPORTED_PRIMITIVE;continue;}
            String key=holder.id().identifier().toString();
            return new RecipeChoice(InstalledCraft.CHOICE,key,semantic(level,key,recipe,width),RecipeChoice.RUNTIME,
                    0,width,width,batches,itemKey(level,expected),expected.getCount(),demand,List.of(),table);
        }
        throw refuse(blocked);
    }

    private static FabricConcreteRecipeChoices.Refused refuse(Reason reason) {
        return new FabricConcreteRecipeChoices.Refused(reason);
    }
}
