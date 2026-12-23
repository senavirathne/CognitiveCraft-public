"""Source-location index for the EK00 P3/P5 audit, separate from player verdicts."""
import re

from runtime import ROOT, digest


ROUTES = {
    "structured": ["KernelCommands.harvest literal", "KernelSession.harvest", "KernelSession.delivery",
                   "BootstrapController", "CapabilityResolver", "BoundedSkillExecutor", "SurvivalGateway"],
    "materialHarvest": ["KernelCommands.gather-log", "KernelSession.gatherLog", "FabricResourceItems.isLog",
                        "KernelSession.delivery", "CapabilityResolver", "SurvivalGateway"],
    "queued": ["KernelCommands.queue literal", "KernelSession.queueHarvest", "WorkerDispatcher",
               "CapabilityResolver", "BoundedSkillExecutor", "SurvivalGateway"],
    "language": ["KernelCommands.ask literal", "LanguageRequests", "KernelSession", "BootstrapController"],
    "legacy": ["VillageCommands food, teach, village, say, auto", "VillageSession", "FarmPort.perform"],
    "craft": ["KernelCommands.craft", "KernelSession.requestCraft", "FabricProductionActivities.installed",
              "InstalledRecipes.discover", "BootstrapController", "CapabilityResolver", "BoundedSkillExecutor",
              "SurvivalGateway", "FabricActivityRecipeEffects"],
    "planned": ["KernelSession.queueProduction", "KernelSession.requestCraft",
                "FabricProductionActivities.planInstalled", "ProductionActivityPlanner.installed",
                "WorkerDispatcher", "BoundedSkillExecutor", "SurvivalGateway", "FabricActivityRecipeEffects"],
    "firstMiss": ["ResearchAdmissionController.CROP_BRIEF", "LocalGenerationAdapter.cropBodyShape",
                  "LocalGenerationAdapter.cropIrBody", "SkillCompiler", "ResearchAdmissionController.ExecutorTrialPort",
                  "VersionedSkillRepository", "KnowledgeAccessStore.recordAcquisition"],
}
WRITERS = {
    "wheat": {"dispatch":"SurvivalGateway.WorldAccess resource wrappers",
              "break":"FabricGatewayWorld.harvest", "collection":"FabricGatewayWorld.pickup",
              "recipient":"FabricGatewayWorld.transferOne","ownership":"run-owned drop and carrier"},
    "log": {"dispatch":"FabricResourceItems.isLog", "break":"FabricGatewayWorld.resourceHarvest",
            "collection":"FabricGatewayWorld.resourcePickup","recipient":"FabricGatewayWorld.resourceTransferOne",
            "ownership":"break eligibility, wind-up, tracked item and component identity"},
    "legacy": {"break":"FarmPort.breakCrop", "collection":["FarmPort.pickUpHarvest","FarmPort.collect"], "recipe":"FarmPort.craft",
               "recipient":"FarmPort.deliver","ownership":"home area, native drops, delayed intake, loose items and surplus",
               "throughEK06":"Harvest added native loot directly to the actor inventory",
               "EK07":["CropDrops.reserve","LiveHarvestDrop","FarmPort.pickUpHarvest","FarmPort.finishHarvest"],
               "throughEK05":"Three wheat become bread without installed recipe matching",
               "EK06":["RecipeManager.getRecipeFor","InstalledRecipes.assemble","FabricRecipeTransactions.apply"]},
    "recipe": {"match":["FabricConcreteRecipeChoices","InstalledRecipes.assemble"],
               "terminal":"FabricRecipeTransactions.apply", "ownership":"prepared slot snapshots"},
    "logistics": {"terminal":["MinecraftTransferAdapter","VillagerTransferAdapter"],
                  "ownership":"registered storage custody or recipient handoff"},
}
SITES = {
    "recipe":r"\b(?:getRecipeManager|assemble|getRemainingItems|FabricRecipeTransactions|InstalledRecipes|InstalledCraft|RecipeProduction|CRAFT_BREAD)\b",
    "product":r"\b(?:CropDelivery|OakLogDelivery|BirchLogDelivery|OakPlankProduction|BirchPlankProduction|StickProduction|WoodenAxeProduction|CraftingTableProduction|CraftingTablePlacement)\b",
    "wheat":r"(?i)\bwheat\b|HARVEST_WHEAT|COLLECT_WHEAT|TRANSFER_WHEAT|PICKUP_WHEAT|WHEAT_SEEDS|\bBREAD\b",
    "nativeMutation":r"\.(?:setBlock|destroyBlock|addFreshEntity|popResource|discard|addItem|removeItem|removeItemNoUpdate|setItem|grow|shrink|setCount|consume|placeItemBackInInventory)\(",
    "caller":r"\b(?:harvest|pickup|transferOne|resourceHarvest|resourcePickup|resourceTransferOne|queueHarvest|delivery|food|villageFood|FarmPort|startApprenticeship|recordAcquisition)\(",
    "defaultOff":r'getOrDefault\("COGNITIVECRAFT_\w+",\s*"false"\)',
    "ingress":r'\bliteral\(',
}


def audit():
    files = {}
    for module in ("core","fabric","providers"):
        for path in sorted((ROOT/module/"src/main/java").rglob("*.java")):
            lines = path.read_text().splitlines()
            matches = {key:[i for i,line in enumerate(lines,1) if re.search(pattern,line)]
                       for key,pattern in SITES.items()}
            if any(matches.values()) or path.stem in {"RecipeChoice","RecipeChoicePlan","RecipeSources",
                    "RequestCodec","RepositoryCodec","SkillCompiler","LocalGenerationAdapter"}:
                files[str(path.relative_to(ROOT))] = {"sha256":digest(path),
                        "sites":{key:rows for key,rows in matches.items() if rows}}
    return {"routes":ROUTES,"writers":WRITERS,"staticMatches":files,
            "productCouplingFiles":sum("product" in row["sites"] for row in files.values()),
            "recipeChoice":{"schema":1,"compatibilityVersion":2,"reader":"RecipeChoice.fromCanonical"},
            "missingW01":{"childrenOffered":0,"generation":"ResearchAdmissionController generation request",
                          "constraint":"LocalGenerationAdapter limits dependencies to the offered count",
                          "playerWitness":"unexecuted"}}
