"""Minecraft Compose transport for the independent I00 gameplay gates."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "e2e"))
from campaigns.crafting.generator import AXE, STICK, COMMANDS
from campaigns.crafting.harness import CraftingHarness, coord
from suite import atomic, read, require
from fetch import retried

from .identity import event_branch

BASELINE = "ea7de8000b2b484b885576c34ed5358274936ce9"
PRODUCTION = ROOT / "fabric/build/libs/ai-villages-0.1.0.jar"
NEW_PLANKS = tuple(f"minecraft:{material}_planks" for material in (
    "acacia", "bamboo", "cherry", "crimson", "dark_oak", "jungle", "mangrove", "pale_oak", "poplar", "spruce", "warped"))
QUALIFICATION_COMPOSE = ROOT / "e2e/parallel_i00/compose-qualification.yml"


def startup_failure(native_log):
    """Report the native startup exception rather than a missing observer field."""
    marker = "CognitiveCraft kernel disabled"
    offset = native_log.rfind(marker)
    if offset < 0:
        return None
    lines = [marker]
    for line in native_log[offset:].splitlines()[1:]:
        if re.match(r"^\[[0-9]{2}:[0-9]{2}:[0-9]{2}\]", line):
            break
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines)[-4000:]


def ready_kernel(state):
    return (isinstance(state, dict) and not state.get("kernelLoading") and all(
        type(state.get(k)) is int and state[k] >= 0 for k in ("needleCalls", "generationCalls")))


def point(value):
    return [value[axis] for axis in ("x", "y", "z")]


def recipe_key(output):
    if output not in (*COMMANDS, *NEW_PLANKS):
        raise ValueError("No integrated player recipe binding for " + output)
    if output == STICK:
        return "sticks"
    return output.removeprefix("minecraft:").replace("_", "-")


def variant_material(output):
    if output not in NEW_PLANKS:
        raise ValueError("No independent variant admission binding for " + output)
    return output.removeprefix("minecraft:").removesuffix("_planks")


def variant_input(output):
    material = variant_material(output)
    suffix = {"bamboo": "block", "crimson": "stem", "warped": "stem"}.get(material, "log")
    return "minecraft:" + material + "_" + suffix


class NativeGameplay(CraftingHarness):
    admission_order = CraftingHarness.admission_order + NEW_PLANKS

    def __init__(self, root, *, profile):
        super().__init__(root, BASELINE)
        metadata = read(self.root / "metadata.json")
        metadata["i00Profile"] = profile
        atomic(self.root / "metadata.json", metadata)

    def start(self, component):
        super().start(component)
        if component != "server":
            return
        latest = self.root / "server/game/logs/latest.log"

        def active():
            if latest.is_file() and (failure := startup_failure(latest.read_text(errors="replace"))):
                atomic(self.root / "kernel-startup-failure.json", {"reason": failure, "nativeLog": "server/game/logs/latest.log"})
                raise RuntimeError("Native I00 kernel startup failed\n" + failure)
            state = self.snapshot()
            return state if ready_kernel(state) and type(state.get("brokerStats", {}).get("calls")) is int else None

        self.wait(active, "Initialized I00 native kernel with both measured model counters", 60)

    def model_calls(self):
        state = self.snapshot()
        return {"needleCalls": state["needleCalls"], "generationCalls": state["brokerStats"]["calls"]}

    def compose(self, *args):
        command = ["docker", "compose", "-p", self.project, "-f", str(ROOT / "e2e/compose.yml"),
                   "-f", str(QUALIFICATION_COMPOSE)]
        deadline = time.monotonic() + 400

        def remaining(delay=0):
            seconds = deadline - time.monotonic()
            if seconds <= delay:
                raise subprocess.TimeoutExpired([*command, *args], 400)
            return seconds

        def invoke(*operation):
            result = subprocess.run([*command, *operation], cwd=ROOT, env=self.env, text=True,
                                    capture_output=True, timeout=remaining())
            if result.returncode:
                # Registry errors can include temporary, signed download URLs.
                result.stderr = re.sub(r'https?://[^"\s]+', '[registry]', result.stderr)
            with (self.root / "docker.log").open("a") as log:
                log.write(result.stdout + result.stderr)
            return result

        if args == ("up", "-d", "ollama"):
            # Retry only the image download, before a service, model or world starts.
            def pull():
                result = invoke("pull", "--policy", "missing", "ollama")
                if result.returncode and re.search(r"connection reset by peer|unexpected EOF|i/o timeout",
                                                   result.stderr, re.I):
                    raise RuntimeError("I00 image download failed: " + result.stderr[-600:])
                return result

            def pause(delay):
                remaining(delay)
                time.sleep(delay)

            image = retried(pull, sleep=pause)
            if image.returncode:
                raise RuntimeError("I00 image download failed: " + image.stderr[-2000:])
        result = invoke(*args)
        if result.returncode:
            raise RuntimeError("Native I00 Compose command failed: " + " ".join(args[:3]) + ": " + result.stderr[-2000:])
        return result

    def recipe_command(self, actor, output, quantity, source, destination, facility=None):
        tail = source + destination
        if output == AXE and facility:
            tail += facility
        return (f"/aivillage kernel production-activity {actor} {recipe_key(output)} {quantity} " + coord(tail))

    def command_text(self, case):
        if case["mode"] != "recipe":
            return super().command_text(case)
        return self.recipe_command(self.citizens["PlayerA"], case["output"], case["quantity"],
                                   self.source, self.destination, self.facility)

    def admission_command_text(self, case):
        output = case.get("output")
        if output not in NEW_PLANKS:
            return super().command_text(case)
        return (f"/aivillage kernel make-variant-planks {variant_material(output)} {self.citizens['PlayerA']} {case['quantity']} "
                + coord(self.source + self.destination))

    def admission_grid(self, output, recipe):
        if output not in NEW_PLANKS:
            return super().admission_grid(output, recipe)
        ingredient = variant_input(output)
        require(len(recipe["ingredients"]) == 1 and recipe["slots"].count(0) == 1
                and all(slot in (-1, 0) for slot in recipe["slots"])
                and ingredient in recipe["ingredients"][0], "Missing installed canonical variant input: " + ingredient)
        return ["" if slot < 0 else ingredient for slot in recipe["slots"]]

    def exact_withdrawals(self, job, receipts):
        from .native_evidence import exact_withdrawals
        return exact_withdrawals(job, receipts)


def witness_identity(metadata, source, jar, profile):
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip()
    ci = metadata.get("ci", {})
    require((metadata.get("sourceCommit"), metadata.get("sourceTree"), metadata.get("releaseSha256")) ==
            (source, tree, jar) and metadata.get("dirty") is False, "Wrong or dirty native I00 candidate")
    require(metadata.get("topology") == "compose" and metadata.get("minecraft") == "26.3"
            and metadata.get("i00Profile") == profile, "Wrong native runtime or profile")
    require((metadata.get("binaries", {}).get("production") or {}).get("sha256") == jar,
            "Native production copy identity differs")
    require(ci.get("GITHUB_REF") == os.environ.get("GITHUB_REF") == "refs/heads/" + event_branch(),
            "Qualification requires the isolated integration branch")
    for key in ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
        require(os.environ.get(key) and ci.get(key) == os.environ[key], f"Wrong native event {key}")
    require(source == ci.get("GITHUB_SHA"), "Event source must be the exact native source")
    return {"source": source, "tree": tree, "productionSha256": jar,
            "run": ci["GITHUB_RUN_ID"], "attempt": ci["GITHUB_RUN_ATTEMPT"]}
