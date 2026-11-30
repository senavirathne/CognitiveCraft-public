#!/usr/bin/env python3
"""Run the existing connectivity profile with explicit client reconnect synchronization."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.checkout / "e2e"))
    import suite

    class SynchronizedHarness(suite.Harness):
        def compose(self, *arguments):
            if arguments == ("build", "minecraft"):
                identity = subprocess.check_output(
                    ["docker", "image", "inspect", "--format", "{{.Id}}", "cognitivecraft-e2e:java25"],
                    text=True).strip()
                suite.require(identity == os.environ["CC_J00_RUNTIME_IMAGE_ID"], "The shared Docker runtime image changed")
                self.event("shared-j00-runtime-image", {"imageId": identity})
                return
            if arguments[0] == "up":
                return super().compose("up", "--no-build", *arguments[1:])
            return super().compose(*arguments)

        def disconnect(self, player):
            offset = len(self.events(player))
            super().disconnect(player)
            self.wait(lambda: any(event["kind"] == "disconnect" for event in self.events(player)[offset:]),
                      "Client driver observed departure")

            def ready():
                state = self.action(player, "snapshot")
                return state if not state["play"] and state["screen"] in {"TitleScreen", "JoinMultiplayerScreen"} else None

            state = self.wait(ready, "Client finished disconnecting to its multiplayer menu")
            self.event("client-disconnect-ready", {"player": player, "screen": state["screen"]})

        def action(self, player, action, **parameters):
            if action != "connect" or player not in self.players:
                return super().action(player, action, **parameters)

            offset = len(self.events(player))
            result = super().action(player, action, **parameters)
            self.wait(lambda: any(event["kind"] == "play" and event["data"]["uuid"] == self.players[player]
                                  for event in self.events(player)[offset:]), "Client driver observed fresh multiplayer play")
            return result

    # Scope the harness substitution to this subprocess. The stock profile,
    # fixture, transports, client mod and gameplay assertions remain the same.
    suite.Harness = SynchronizedHarness
    sys.argv = ["suite.py", "--profile", "smoke", "--topology", "compose", "--root", str(args.root)]
    suite.main()


if __name__ == "__main__":
    main()
