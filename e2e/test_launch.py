"""A fresh client installation owns its native directory across all restarts."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import launch


class ClientLaunchTest(unittest.TestCase):
    def command(self, root, player):
        args = ["launch.py", "client", "--root", str(root), "--player", player]
        with (patch.object(sys, "argv", args), patch.dict(os.environ, SDL_VIDEO_DRIVER="offscreen"),
              patch.object(launch, "install_mods"), patch.object(launch, "digest", return_value=""),
              patch.object(launch.signal, "signal"), patch.object(launch.subprocess, "run", return_value=Mock(stderr="")),
              patch.object(launch.subprocess, "Popen", return_value=Mock(pid=1, returncode=0, poll=lambda: 0)) as start):
            launch.main()
        return start.call_args.args[0]

    def test_concurrent_clients_extract_separately_and_restart_with_identical_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            targets = set()
            for world in ("conversation", "safety"):
                for player in ("PlayerA", "PlayerB"):
                    command = self.command(Path(tmp) / world, player)
                    self.assertEqual(command, self.command(Path(tmp) / world, player))
                    directory, = [s for s in command if s.startswith("-Dorg.lwjgl.system.SharedLibraryExtractDirectory=")]
                    self.assertNotIn(directory, targets)
                    targets.add(directory)
