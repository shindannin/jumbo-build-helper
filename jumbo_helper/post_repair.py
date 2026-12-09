"""Apply the source-only link screen to an optimized plan before final build/export."""
from pathlib import Path

from .config import CompilerOnlyChecker
from .link_risk import repair_partition
from .range_initializers import RangeChecks
from .verification import AsyncVerifier


def include_directories(command):
    directories = []
    args = iter(command[1:])
    for arg in args:
        if arg in ("-I", "/I", "-isystem"):
            path = next(args, "")
        elif arg.startswith(("-I", "/I")):
            path = arg[2:]
        else:
            continue
        if path:
            directories.append(Path(path).resolve())
    return directories


def repair_search_result(result, command, workers, timeout, progress, *, defer_to_link=False):
    original = result["best_groups"]
    progress.phase(f"screening cross-jumbo link risks: up to {workers} scan workers")
    groups, report = repair_partition([[Path(p) for p in g] for g in original], include_directories(command),
                                      on_progress=progress.task_detail, workers=workers)
    result["link_risk"] = report
    if report["collisions"]:
        for issue in report["collisions"]:
            progress.write(f"LINK RISK {issue['symbol']}: {issue['review']}")
        report["repair"]["standalone_candidates"] = sorted({site["source"] for issue in report["collisions"]
            if issue["review"] == "also_predicted_in_original_sources" for site in issue["definitions"]})
        if defer_to_link:
            report["repair"]["deferred_to_final_link"] = True
            progress.write("LINK RISK unresolved; verifying original partition in the library and consumer")
            return
        reason = "link_risk_unresolved"
    elif not report["repair"]["cuts"]:
        progress.write("LINK RISK no matching collisions")
        return
    else:
        passed = {tuple(c["sources"]) for c in result["checks"] if c["status"] == "pass"}
        missing = [tuple(g) for g in groups if tuple(map(str, g)) not in passed]
        progress.phase(f"checking repaired partition: {len(missing)} new groups")
        checker = CompilerOnlyChecker()
        verifier = AsyncVerifier(command, workers, timeout, checker, on_event=progress.event)
        try:
            checks = RangeChecks((), verifier, checker.check_status, None, None)
            ok = all(checks.batch(missing))
        finally:
            verifier.close()
        result["checks"].extend(verifier.checks)
        result["compile_calls"] += len(verifier.checks)
        result["compile_seconds"] += sum(c["seconds"] for c in verifier.checks)
        result["peak_active_compiles"] = max(result["peak_active_compiles"], verifier.peak_active)
        result["stats"]["compiler_failed_groups"] += sum(c["status"] == "fail" for c in verifier.checks)
        report["repair"]["new_compile_calls"] = len(verifier.checks)
        if ok:
            result["search_best_groups"] = original
            result["best_groups"] = [list(map(str, g)) for g in groups]
            result["best_group_count"] = len(groups)
            progress.write(f"LINK RISK repaired: {len(original)} -> {len(groups)} groups")
            return
        reason = "link_risk_candidate_compile_failed"

    result.update(search_best_groups=original, best_groups=[], best_group_count=None,
                  stop_reason=reason, verified=False)
