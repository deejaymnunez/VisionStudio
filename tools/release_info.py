"""Prints the version of this source as JSON, for the build workflow:  {"version": "26.1", "build": 3, "version_info": "26.1.0.3", "tag": "v26.1-build3"}"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def read(path=None):
    path = path or os.path.join(os.path.dirname(HERE), "VisionStudio.py")
    text = open(path, encoding="utf-8").read()
    version = re.search(r'^APP_VERSION = "([0-9]+\.[0-9]+(?:\.[0-9]+)?)"', text, re.M).group(1)
    build = int(re.search(r"^BUILD_NUMBER = ([0-9]+)", text, re.M).group(1))
    parts = (version.split(".") + ["0", "0"])[:3]
    return {"version": version, "build": build, "version_info": ".".join(parts + [str(build)]),
            "tag": f"v{version}" if build == 0 else f"v{version}-build{build}"}


if __name__ == "__main__":
    json.dump(read(), sys.stdout)
    sys.stdout.write("\n")
