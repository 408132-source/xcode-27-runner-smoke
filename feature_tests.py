from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile


UPSTREAM = Path("upstream/src/ios/default_mount/usr/local/bin")
NAMES = ("features", "engineer", "project", "migration", "engineering-mcp", "device")
DEFAULT = {
    "diagnostics": True,
    "build": True,
    "cache": False,
    "migration": True,
    "mcp": False,
    "device": False,
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    with tempfile.TemporaryDirectory(prefix="minis-feature-ci-") as tmp:
        root = Path(tmp).resolve()
        tools = root / "bin"
        tools.mkdir()
        prefs = root / "preferences"
        for name in NAMES:
            src = UPSTREAM / ("minis-" + name)
            dst = tools / src.name
            shutil.copy2(src, dst)
            if name == "features":
                text = dst.read_text()
                old = "ROOT=Path('/root/.minis-engineering')"
                require(text.count(old) == 1, "feature preference root changed")
                dst.write_text(text.replace(old, "ROOT=Path(" + repr(str(prefs)) + ")"))

        def call(name, *args, stdin=None, rc=0):
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(tools / ("minis-" + name)), *map(str, args)],
                input=stdin, text=True, capture_output=True, timeout=30,
            )
            require(result.returncode == rc,
                    f"{name} {args}: rc {result.returncode}, expected {rc}; {result.stderr[:160]}")
            return result.stdout

        state = json.loads(call("features", "show"))
        require(state == DEFAULT, "unexpected defaults")
        device = json.loads(call("device", "snapshot", "--enable-readonly", rc=2))
        require(device.get("status") == "invalid_input_or_response",
                "disabled device diagnostics did not refuse the request")
        print("PASS device diagnostics remain disabled by default")
        for key, initial in DEFAULT.items():
            changed = json.loads(call("features", "set", key, "off" if initial else "on"))
            require(changed[key] is (not initial), "toggle did not update " + key)
            reread = json.loads(call("features", "show"))
            require(reread == changed, "toggle did not persist across processes: " + key)
            state = json.loads(call("features", "set", key, "on" if initial else "off"))
            require(state == DEFAULT, "toggle did not restore default: " + key)
        print("PASS six feature switches persist across fresh processes")

        project = root / "fixture"
        project.mkdir()
        (project / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\nproject(ci C)\n")
        identified = json.loads(call("engineer", "identify", project))
        require(identified["status"] == "identified", "diagnostics positive control")
        call("features", "set", "diagnostics", "off")
        denied = json.loads(call("engineer", "identify", project, rc=2))
        require(denied["status"] == "error", "diagnostics gate negative control")
        call("features", "set", "diagnostics", "on")
        print("PASS diagnostics gate positive and negative controls")

        call("features", "set", "build", "off")
        build_denied = json.loads(call(
            "project", "run", project, "--trusted-project", "--manual-run", rc=2
        ))
        require(build_denied["commands_run"] == 0 and build_denied["reason"] == "feature_disabled",
                "disabled build was not refused before execution")
        call("features", "set", "build", "on")
        print("PASS disabled build refused before running commands")

        def list_tools():
            raw = '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}\n'
            result = json.loads(call("engineering-mcp", "--project", project, stdin=raw))
            return [item["name"] for item in result["result"]["tools"]]

        require(list_tools() == [], "MCP should be hidden by default")
        call("features", "set", "mcp", "on")
        require(len(list_tools()) == 4, "MCP positive control")
        call("features", "set", "diagnostics", "off")
        require(list_tools() == ["development_health"], "MCP diagnostics sub-gate")
        call("features", "set", "diagnostics", "on")
        call("features", "set", "mcp", "off")
        require(list_tools() == [], "MCP disable did not hide tools")
        print("PASS MCP default-off and module sub-gates")

        prefs.mkdir(parents=True, exist_ok=True)
        (prefs / "features.json").write_text("{}")
        call("features", "show", rc=2)
        call("engineer", "identify", project, rc=2)
        require(list_tools() == [], "invalid preferences did not fail closed")
        print("PASS invalid preferences fail closed")

    print("PASS feature preference CI tests")


if __name__ == "__main__":
    main()
