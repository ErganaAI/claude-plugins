"""The name of the file where this version of the plugin keeps the fields Ergana takes (server-fields.py)."""
import json
import os

with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins", "ergana", ".claude-plugin",
                       "plugin.json"), encoding="utf-8") as handle:
    NAME = "server-fields-%s.json" % json.load(handle)["version"]

if __name__ == "__main__":
    print(NAME)
