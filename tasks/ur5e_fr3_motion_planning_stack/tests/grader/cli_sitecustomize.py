import importlib.machinery
import importlib.util
import os
import runpy
import sys

startup_directory = os.path.realpath(os.path.dirname(__file__))
search_path = [entry for entry in sys.path if os.path.realpath(entry) != startup_directory]
original = importlib.machinery.PathFinder.find_spec('sitecustomize', search_path)
if original is not None and original.loader is not None:
    candidate = importlib.util.module_from_spec(original)
    sys.modules[__name__] = candidate
    original.loader.exec_module(candidate)
runpy.run_path(os.path.join(startup_directory, '_ale_cli_timing.py'))['install_from_environment']()
