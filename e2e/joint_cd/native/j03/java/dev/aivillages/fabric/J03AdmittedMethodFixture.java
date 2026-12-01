package dev.aivillages.fabric;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.world.level.storage.LevelResource;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

/** Installs prior qualified method bytes before A opens a fresh tagged test world. */
public final class J03AdmittedMethodFixture implements ModInitializer {
    @Override
    public void onInitialize() {
        ServerLifecycleEvents.SERVER_STARTING.register(server -> {
            if(!"assistance-20261028".equals(System.getProperty("cognitivecraft.j03.world")))
                throw new IllegalStateException("J03-only fixture requires its dedicated world");
            Path from=Path.of(System.getProperty("cognitivecraft.j03.skills"));
            Path to=server.getWorldPath(LevelResource.ROOT).resolve("data/cognitivecraft/skills/v1");
            if(Files.exists(to))throw new IllegalStateException("Unexpected existing test skill repository");
            try(var files=Files.walk(from)) {
                for(var file:files.filter(Files::isRegularFile).toList()) {
                    var target=to.resolve(from.relativize(file));
                    Files.createDirectories(target.getParent());
                    Files.copy(file,target);
                }
            } catch(IOException failed) {
                throw new IllegalStateException("Qualified I00 method bytes unavailable",failed);
            }
        });
    }
}
