import argparse
import json
import sys
from pathlib import Path

from engine.assistant import draft
from engine.compiler import compile_installation
from engine.diagnosis import diagnose
from engine.release import release
from engine.workflow import compare, run, suite, validate


def load(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def main():
    parser = argparse.ArgumentParser(description="Energy installation simulation and EMS testing")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "validate", "run", "suite", "compare", "draft", "release", "diagnose", "evidence"):
        cmd = commands.add_parser(name)
        cmd.add_argument("config", type=Path)
        if name in ("suite", "release"):
            cmd.add_argument("--jobs", type=int, default=1)
        if name == "release":
            cmd.add_argument("--junit", type=Path)
        if name in ("run", "validate"):
            cmd.add_argument("--controller-image", action="append", default=[])
        if name == "run":
            cmd.add_argument("--archive", type=Path, help="persist trace and settlement rows to this directory")
        if name == "compare":
            cmd.add_argument("candidate", type=Path)
        if name == "suite":
            cmd.add_argument("controllers", type=Path)
        if name == "draft":
            cmd.add_argument("--request", required=True)
            cmd.add_argument("--endpoint", required=True)
            cmd.add_argument("--model", required=True)
    field = commands.add_parser("field", help="reproduce a published field case")
    field.add_argument("case", choices=["eigg", "qiling", "leaf", "epfl"])
    field.add_argument("--output", type=Path, default=Path("out/field"))
    field.add_argument("--rebuild", action="store_true", help="rebuild packaged data from pinned upstream files")
    commands.add_parser("mcp")
    comparison_parser = commands.add_parser("controller-comparison", help="compare supervisory controller results")
    comparison_parser.add_argument("--url", help="run the acceptance scenario against this EMS endpoint")
    comparison_parser.add_argument("--version", default="1", help="EMS version used with --url")
    study_parser = commands.add_parser("controller-study", help="reproduce the multi-installation controller comparison")
    study_parser.add_argument("--output", type=Path, default=Path("out/controller-verification"))
    study_parser.add_argument("--traces", action="store_true")
    trial_parser = commands.add_parser("workflow-trial", help="summarize paired usability and effort observations")
    trial_parser.add_argument("config", type=Path, help="trial observations CSV")
    mutations = commands.add_parser("campaign")
    mutations.add_argument("--summary", action="store_true")
    gateway = commands.add_parser("openems")
    gateway.add_argument("config", type=Path)
    gateway.add_argument("devices", type=Path)
    gateway.add_argument("--port", type=int, default=8084)
    gateway.add_argument("--password-env")
    workspace = commands.add_parser("workspace")
    workspace.add_argument("--host", default="127.0.0.1")
    workspace.add_argument("--port", type=int, default=3000)
    workspace.add_argument("--allow-controller", action="append", default=[])
    workspace.add_argument("--controller-image", action="append", default=[])
    workspace.add_argument("--runs", type=Path, default=Path("out/workspace-runs"))
    argv = sys.argv[1:]
    if argv[:1] == ["acceptance"]:
        argv[0] = "controller-comparison"
    args = parser.parse_args(argv)
    if args.command == "openems":
        from engine.openems import serve

        try:
            serve(load(args.config), args.config.parent, load(args.devices), args.port, args.password_env)
        except KeyboardInterrupt:
            return 0
        except (ValueError, KeyError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        return 0
    if args.command == "controller-study":
        from field.controller_verification import study

        try:
            print(json.dumps(study(args.output, traces=args.traces), indent=2, allow_nan=False))
            return 0
        except (ValueError, KeyError, TypeError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    if args.command == "workflow-trial":
        from engine.workflow_trial import trial

        try:
            print(json.dumps(trial(args.config), indent=2, allow_nan=False))
            return 0
        except (ValueError, KeyError, TypeError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    if args.command == "controller-comparison":
        from engine.acceptance import acceptance

        try:
            result = acceptance(args.url, args.version)
            print(json.dumps(result, indent=2, allow_nan=False))
            return {"passed": 0, "failed": 1, "execution_error": 2}[result["status"]]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    if args.command == "campaign":
        from engine.campaign import campaign

        report = campaign()
        if args.summary:
            for case in report["cases"].values():
                case.pop("traces")
        print(json.dumps(report, indent=2, allow_nan=False))
        return 0 if report["passed"] else 1
    if args.command == "field":
        from field.cases import execute
        try:
            result = execute(args.case, args.output, args.rebuild)
            print(json.dumps(result, indent=2, allow_nan=False))
            if result["status"] == "execution_error":
                return 2
            return int(any(test["status"] != "passed" for test in result["tests"].values()))
        except (ValueError, KeyError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    if args.command == "mcp":
        from engine.interop import serve
        serve()
        return 0
    if args.command == "workspace":
        from ui.server import serve
        try:
            serve(args.host, args.port, args.allow_controller, args.runs, args.controller_image)
        except KeyboardInterrupt:
            return 0
        except OSError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        return 0
    try:
        config = load(args.config)
        path = args.config.parent
        adapters = None
        if args.command in ("run", "validate"):
            from engine.isolation import adapter, images
            adapters = {"python": adapter(images(args.controller_image))}
        match args.command:
            case "inspect":
                result = compile_installation(config["installation"]).manifest()
            case "validate":
                model, exp = validate(config, path, adapters=adapters)
                result = {"intervals": len(exp.gateway), "interface": model.manifest()}
            case "run":
                result = run(config, path, archive=args.archive, adapters=adapters)
            case "suite":
                result = suite(config, load(args.controllers), path, jobs=args.jobs)
            case "compare":
                result = compare(config, load(args.candidate))
            case "evidence":
                from engine.evidence import qualification

                result = qualification(config, path)
            case "diagnose":
                result = diagnose(config)
            case "release":
                result = release(config, path, jobs=args.jobs)
                if args.junit:
                    from engine.reporting import junit

                    junit(result, args.junit)
            case "draft":
                result = draft(config, path, args.request, args.endpoint, args.model)
        json.dump(result, sys.stdout, indent=2, allow_nan=False)
        print()
        if args.command in ("release", "evidence"):
            return {"passed": 0, "failed": 1, "inconclusive": 1, "execution_error": 2}[result["status"]]
        runs = ()
        if args.command == "suite":
            runs = result.values()
        elif args.command == "run":
            runs = (result,)
        if any(record.get("status") == "execution_error" for record in runs):
            return 2
        if any(test["status"] in ("failed", "inconclusive") for record in runs
               for test in record.get("tests", {}).values()):
            return 1
        return 0
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, OverflowError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
