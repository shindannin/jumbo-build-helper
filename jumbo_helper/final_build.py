"""Verify a concrete VC++ partition by rebuilding its library and consumer."""
from collections import Counter
from heapq import heappop, heappush
from itertools import combinations
from pathlib import Path, PureWindowsPath
from hashlib import sha256
import locale
import os
import math
import ntpath
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

from .diagnostics import DuplicateLog, jumbo_indices
from .export import export_partition
from .resume import detach_sources
from .link_origin import definition_owners, locate_sources


def build_config(raw, base):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("final_build must be an object")
    options = {}
    roles = {"project": "static library .vcxproj", "consumer": "EXE/DLL .vcxproj that links the library"}
    missing = [f"final_build.{key} ({role})" for key, role in roles.items()
               if not isinstance(raw.get(key), str) or not raw[key].strip()]
    if missing:
        raise ValueError("link verification requires " + " and ".join(missing) +
                         " in the config JSON. Use --compile-only for compilation alone.")
    for name in roles:
        path = (base / raw[name]).resolve()
        if path.suffix.lower() != ".vcxproj" or not path.is_file():
            raise ValueError(f"invalid final_build.{name}: {path}")
        options[name] = str(path)
    if options["project"] == options["consumer"]:
        raise ValueError("final_build.consumer must be the EXE/DLL project that links the library in final_build.project")
    for name, default in (("configuration", "Release"), ("platform", "x64"), ("msbuild", "MSBuild.exe")):
        value = raw.get(name, default)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid final_build.{name}")
        options[name] = value
    limit = raw.get("timeout_seconds", 1800)
    if not isinstance(limit,(int,float)) or not math.isfinite(limit) or limit <= 0:
        raise ValueError("invalid final_build.timeout_seconds")
    options["timeout_seconds"] = limit
    return options


def msbuild_path(path):
    # MSBuild unescapes percent sequences when assigning an item identity.
    return ''.join('%'+format(ord(c),'02X') if c in "%$@();'*?" else c for c in str(path))


def remove_previous_wrappers(target, previous, for_repair):
    """Save active wrapper items before replacement so missing originals can inherit their settings."""
    donors = {}
    if previous:
        items = ET.SubElement(target, "ItemGroup")
        for index, (wrapper, sources) in enumerate(previous.items()):
            matching = f"@(ClCompile->WithMetadataValue('FullPath','{msbuild_path(wrapper)}'))"
            if for_repair:
                item = f"_JBHPrevious{index}"
                ET.SubElement(items, item, Include=matching)
                ET.SubElement(items, item, Remove=f"@({item}->WithMetadataValue('ExcludedFromBuild','true'))")
                for source in sources:
                    donors.setdefault(source, []).append(f"@({item})")
            ET.SubElement(items, "ClCompile", Remove=matching)
    return donors


def restored_object_name(source):
    # Different source directories can contain identically named originals.
    digest = sha256(os.fsencode(os.path.normcase(source))).hexdigest()[:20]
    return f"jbh_original_{digest}.obj"


def restore_missing_input(target, source, donors, standalone):
    """Recover an absent ClCompile only from a unique, active wrapper that contained it."""
    items = ET.SubElement(target, "ItemGroup")
    ET.SubElement(items, "_JBHDonor", Include=";".join(donors), Condition="'@(_JBHSource->Count())' == '0'")
    count = "'@(_JBHDonor->Count())'"
    ET.SubElement(target, "Error", Condition=count+" > 1",
                  Text="Multiple active previous jumbo items contain: "+source)
    ET.SubElement(target, "Message", Condition=count+" == 1", Importance="High",
                  Text="JBH restoring missing ClCompile from @(_JBHDonor): "+source)
    items = ET.SubElement(target, "ItemGroup", Condition=count+" == 1")
    recovered = ET.SubElement(items, "_JBHSource", Include=f"@(_JBHDonor->'{msbuild_path(source)}')")
    # A wrapper may have explicitly named its own .obj. The replacement inputs
    # must each produce their own object, including when several share a donor.
    ET.SubElement(recovered, "ObjectFileName").text = "$(IntDir)" + (restored_object_name(source) if standalone else "")
    ET.SubElement(items, "ClCompile", Include="@(_JBHSource)")
    ET.SubElement(items, "_JBHDonor", Remove="@(_JBHDonor)")


def write_targets(directory, groups, direct, options, track_progress=False):
    project = ET.Element("Project", xmlns="http://schemas.microsoft.com/developer/msbuild/2003")
    stems = Counter(PureWindowsPath(p).stem.casefold() for group in groups for p in group)
    for field, build_target in (("project", "Lib"), ("consumer", "Link")):
        scope = "'$(MSBuildProjectFullPath)' == '" + msbuild_path(options[field]) + "'"
        # Defaults apply to both original items and generated jumbo inputs;
        # explicit per-file compiler metadata keeps precedence.
        defaults = ET.SubElement(project, "ItemDefinitionGroup", Condition=scope)
        cl = ET.SubElement(defaults, "ClCompile")
        jobs = options.get("jobs", 1)
        ET.SubElement(cl, "MultiProcessorCompilation").text = "true" if jobs > 1 else "false"
        ET.SubElement(cl, "ProcessorNumber").text = str(jobs)
        if track_progress:
            manifest = msbuild_path(directory / (field + ".inputs"))
            start = ET.SubElement(project, "Target", Name="JBHInputs"+build_target,
                                  BeforeTargets="ClCompile", Condition=scope)
            items = ET.SubElement(start, "ItemGroup")
            ET.SubElement(items, "_JBHInput", Include="@(ClCompile)",
                          Condition="'%(ClCompile.ExcludedFromBuild)' != 'true'")
            ET.SubElement(start, "WriteLinesToFile", File=manifest,
                          Lines="@(_JBHInput->'%(FullPath)')", Encoding="UTF-8", Overwrite="true")
            link_start = ET.SubElement(project, "Target", Name="JBHStarting"+build_target,
                                       BeforeTargets=build_target, Condition=scope)
            ET.SubElement(link_start, "WriteLinesToFile", File=msbuild_path(directory/(field+".linking")),
                          Lines=build_target, Overwrite="true")
        stamp = ET.SubElement(project, "Target", Name="JBHVerified"+build_target,
                              AfterTargets=build_target, Condition=scope)
        ET.SubElement(stamp, "WriteLinesToFile", File=msbuild_path(directory/(field+".ok")),
                      Lines="$(TargetPath)", Overwrite="true")
        if field == "consumer":
            link_options=ET.SubElement(project,"ItemDefinitionGroup",Condition=scope)
            link=ET.SubElement(link_options,"Link")
            additional = ET.SubElement(link, "AdditionalOptions")
            additional.text = "%(AdditionalOptions) /VERBOSE:LIB"
            if track_progress and options.get("fast_repair"):
                # Isolate only the Link task's tracking. CL keeps its normal
                # dependency tracking and the linker must create fresh evidence.
                # Incremental LINK can reuse its .ilk without opening a library
                # whose contents did not change. Always check this candidate.
                additional.text += " /INCREMENTAL:NO"
                ET.SubElement(link, "TrackerLogDirectory").text = msbuild_path(directory) + "\\"
                continue
            # Rebuild creates fresh linker tracking logs. Require evidence that
            # this consumer opened the library just produced by the first stage.
            track=ET.SubElement(stamp,"ItemGroup")
            ET.SubElement(track,"_JBHReads",Include="$(TLogLocation)link.read.*.tlog")
            ET.SubElement(stamp,"Copy",SourceFiles="@(_JBHReads)",DestinationFolder=msbuild_path(directory))
            continue
        if track_progress and direct and options.get("repair_inputs"):
            ET.SubElement(stamp, "WriteLinesToFile", File=msbuild_path(directory/"compiled-objects.txt"),
                          Lines="@(_JBHInput->'%(FullPath)|%(ObjectFileName)')", Encoding="UTF-8", Overwrite="true")
            ET.SubElement(stamp, "WriteLinesToFile", File=msbuild_path(directory/"archived-inputs.txt"),
                          Lines="@(Lib->'%(FullPath)')", Encoding="UTF-8", Overwrite="true")
        target = ET.SubElement(project,"Target",Name="JBHSelectInputs",BeforeTargets="PrepareForBuild",Condition=scope)
        ET.SubElement(target,"WriteLinesToFile",File=msbuild_path(directory/"selected.ok"),Lines="candidate",Overwrite="true")
        donors = remove_previous_wrappers(target, options.get("previous_wrappers"), options.get("repair_inputs"))
        for index, group in enumerate(groups):
            for offset, source in enumerate(group):
                items = ET.SubElement(target,"ItemGroup")
                ET.SubElement(items,"_JBHSource",Include=f"@(ClCompile->WithMetadataValue('FullPath','{msbuild_path(source)}'))")
                if source in donors:
                    restore_missing_input(target, source, donors[source], source in direct)
                ET.SubElement(target, "Error", Condition="'@(_JBHSource->Count())' != '1'",
                              Text="Missing or duplicate ClCompile item: "+source)
                excluded = "'%(_JBHSource.ExcludedFromBuild)' == 'true'"
                if options.get("repair_inputs"):
                    ET.SubElement(target, "Message", Condition=excluded, Importance="High",
                                  Text="JBH re-enabling configured input for this build: "+source)
                else:
                    ET.SubElement(target, "Error", Condition=excluded, Text="Excluded ClCompile item: "+source)
                edits = ET.SubElement(target,"ItemGroup")
                if source in direct:
                    if options.get("repair_inputs"):
                        same_stem = stems[PureWindowsPath(source).stem.casefold()] > 1
                        when = {} if same_stem else {"Condition": excluded}
                        ET.SubElement(edits, "ClCompile", Remove="@(_JBHSource)", **when)
                        restored = ET.SubElement(edits, "ClCompile", Include="@(_JBHSource)", **when)
                        ET.SubElement(restored, "ExcludedFromBuild").text = "false"
                        if same_stem:
                            # Preserve an explicit object name or directory, giving each
                            # directory-valued /Fo a unique filename for this source.
                            obj = "%(_JBHSource.ObjectFileName)"
                            name = restored_object_name(source)
                            ET.SubElement(restored, "ObjectFileName", Condition=f"'{obj}' == ''").text = "$(IntDir)" + name
                            ET.SubElement(restored, "ObjectFileName", Condition=f"HasTrailingSlash('{obj}')").text = obj + name
                else:
                    ET.SubElement(edits,"ClCompile",Remove="@(_JBHSource)")
                    if offset == 0:
                        dest=msbuild_path(directory/f"jumbo_{index:04}.cpp")
                        wrapper = ET.SubElement(edits,"ClCompile",Include=f"@(_JBHSource->'{dest}')")
                        if options.get("repair_inputs"):
                            ET.SubElement(wrapper, "ExcludedFromBuild").text = "false"
                            # A source-specific /Fo would hide this jumbo's number in a
                            # linker diagnostic. The standalone original keeps its /Fo.
                            obj = "%(_JBHSource.ObjectFileName)"
                            ET.SubElement(wrapper, "ObjectFileName",
                                          Condition=f"'{obj}' != '' and !HasTrailingSlash('{obj}')").text = "$(IntDir)"
                ET.SubElement(edits,"_JBHSource",Remove="@(_JBHSource)")
    path = directory/"candidate.targets"
    ET.ElementTree(project).write(path,encoding="utf-8",xml_declaration=True)
    return path


def standalone_archive_members(directory, project, direct):
    """Return unique archive member names backed by one standalone compile input."""
    base = PureWindowsPath(project).parent
    originals = {PureWindowsPath(p) for p in direct}
    compiled = {}
    for line in (directory/"compiled-objects.txt").read_text(encoding="utf-8-sig").splitlines():
        source_name, object_name = line.split("|")
        source = PureWindowsPath(source_name)
        # VC++ uses <source stem>.obj when ObjectFileName is empty or a directory.
        obj = PureWindowsPath(object_name)
        if not object_name or object_name.endswith(("/", "\\")):
            obj /= source.stem + ".obj"
        path = PureWindowsPath(ntpath.normpath(base / obj))
        # A shared object path cannot identify which source supplied the symbol.
        compiled[path] = source in originals and path not in compiled
    archived = [PureWindowsPath(ntpath.normpath(p))
                for p in (directory/"archived-inputs.txt").read_text(encoding="utf-8-sig").splitlines()]
    counts = Counter(p.name.casefold() for p in archived)
    return {p.name.casefold() for p in archived if compiled.get(p) and counts[p.name.casefold()] == 1}


def standalone_archive_warning(line, members):
    """Both named .obj members must belong to different standalone originals."""
    if re.search(r'\.lib\s*\(', line, re.I):
        # An input library can contain a different member with the same basename.
        return False
    parts = re.split(r"\s*:\s*(?:warning|警告)\s+LNK4006\s*:", line, maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return False
    left = re.split(r"[>(]", parts[0])[-1].strip().rstrip(")").strip('"')
    first = PureWindowsPath(left).name.casefold()
    if first not in members:
        return False
    # The reference to the second member follows the symbol in English and
    # Japanese diagnostics. Match the complete name including embedded spaces.
    right = re.search(r'(?:already\s+defined\s+in\s+|(?:は|が)\s*(?:(?:既に|すでに)\s*)?)'
                      r'(.+?\.obj)\b', parts[1], re.I)
    if not right:
        return False
    second = PureWindowsPath(right[1].rsplit('(', 1)[-1].strip().strip('"')).name.casefold()
    return second in members and second != first


def attempt(groups, direct, options, directory, progress):
    direct = set(direct)
    export_partition({"verified":True,"best_groups":groups,"standalone_sources":list(direct)},directory)
    targets=write_targets(directory,groups,direct,options,track_progress=True)
    stages=[]
    for field in ("project","consumer"):
        started = time.monotonic()
        target = "Build" if field == "consumer" and options.get("fast_repair") else "Rebuild"
        progress.phase(f"final build: {field} attempt={int(directory.name) + 1} {Path(options[field]).name} target={target} compile_jobs={options.get('jobs', 1)}")
        cmd=[options["msbuild"],options[field],"/nologo","/t:"+target,"/v:minimal",
             "/p:Configuration="+options["configuration"],"/p:Platform="+options["platform"],
             "/p:ForceImportAfterCppTargets="+str(targets)]
        # The library was just rebuilt. Do not rebuild it a second time as a reference.
        if field=="consumer":
            cmd.append("/p:BuildProjectReferences=false")
        logfile=directory/(field+".log")
        cmd.append("/flp:LogFile="+str(logfile)+";Encoding=UTF-8;Verbosity=normal")
        console_log = directory/(field+".stdout")
        try:
            with console_log.open("wb") as console, subprocess.Popen(cmd, stdout=console, stderr=subprocess.STDOUT) as run:
                progress.watch_build_log(logfile, run.pid, attempt=int(directory.name) + 1)
                try:
                    rc = run.wait(timeout=options["timeout_seconds"])
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    run.kill()
                    run.wait()
                    raise
        except (OSError,subprocess.TimeoutExpired) as exc:
            progress.write(f"LINK ERROR {field} {exc}")
            rc=None
        marker=directory/(field+".ok")
        library = os.path.normcase(os.path.normpath(stages[0]["target"])) if field == "consumer" else None
        verbose_evidence = False
        duplicate_log = DuplicateLog()
        diagnostic = None
        file_access_failure = False
        forced_output = False
        source_log = logfile if logfile.is_file() and logfile.stat().st_size else console_log
        encoding = "utf-8-sig" if source_log == logfile else locale.getpreferredencoding(False)
        if source_log.is_file():
            with source_log.open(encoding=encoding, errors="replace") as stream:
                while lines := stream.readlines(65536):
                    progress.write("FINAL BUILD OUTPUT\n"+''.join(lines).rstrip())
                    for line in lines:
                        duplicate_log.feed(line)
                        if re.search(r"\bLNK4088\b", line, re.I):
                            forced_output = True
                        if not diagnostic and re.search(r"\b(?:fatal error|error)\b|エラー", line, re.I):
                            diagnostic = line.strip()
                        if re.search(r"\b(?:LNK1104|LNK1201|C1041)\b", line, re.I):
                            file_access_failure = True
                        if library and not verbose_evidence and re.search(r"(?i)(?:searching|検索)",line):
                            paths=re.findall(r'(?i)[a-z]:[\\/][^:"<>]*?\.lib(?=[:\s]|$)',line)
                            verbose_evidence = any(os.path.normcase(os.path.normpath(p))==library for p in paths)
        duplicates = duplicate_log.finish()
        dormant_candidates = False
        if field == "project" and options.get("repair_inputs") and direct and duplicates and rc == 0:
            try:
                members = standalone_archive_members(directory, options["project"], direct)
                dormant_candidates = all(standalone_archive_warning(line, members) for line in duplicates)
            except (OSError, ValueError) as exc:
                progress.write(f"LINK ARCHIVE could not verify standalone object names: {exc}")
            if dormant_candidates:
                progress.write(f"LINK ARCHIVE {len(duplicates)} duplicate warning(s) between standalone members; checking consumer")
        ok=rc==0 and marker.is_file() and not forced_output and (not duplicates or dormant_candidates)
        if field=="project":
            ok=ok and (directory/"selected.ok").is_file()
        evidence=None
        if field=="consumer" and ok:
            for tracking in directory.glob("link.read.*.tlog"):
                try:
                    with tracking.open(encoding="utf-16", errors="strict") as records:
                        if any(os.path.normcase(os.path.normpath(line.rstrip("\r\n")))==library for line in records):
                            evidence=stages[0]["target"]
                            break
                except (OSError, UnicodeError) as exc:
                    progress.write(f"LINK TRACKING unreadable {tracking.name}: {exc}")
            if not evidence and verbose_evidence:
                evidence = stages[0]["target"]
            ok=evidence is not None
            if not ok:
                progress.write("LINK ERROR consumer link tracking did not confirm the candidate library")
        artifact=marker.read_text(encoding="utf-8-sig",errors="replace").strip() if marker.is_file() else None
        expected_suffixes={".lib"} if field=="project" else {".exe",".dll"}
        ok=ok and bool(artifact and Path(artifact).suffix.lower() in expected_suffixes and Path(artifact).is_file())
        elapsed = time.monotonic() - started
        progress.write(f"LINK STAGE {field} target={target} verified={ok} rc={rc} elapsed={elapsed:.1f}s")
        blocked = None
        if rc is None:
            blocked = "MSBuild could not start or exceeded its timeout"
        elif not ok and rc == 0 and not duplicates:
            blocked = "missing verification marker, artifact or library tracking evidence"
        elif not ok and file_access_failure:
            blocked = "MSBuild reported a file access failure"
        stages.append(dict(repair_blocked=blocked,elapsed_seconds=elapsed,stage=field,project=options[field],returncode=rc,verified=ok,
                           target=artifact,msbuild_target=target,
                           duplicates=duplicates,standalone_archive_warnings=dormant_candidates,linked_library=evidence))
        if not ok:
            for duplicate in duplicates[:5]:
                progress.write(f"LINK FAILURE {field} {duplicate}")
            if diagnostic and not duplicates:
                progress.write(f"LINK ERROR {field} {diagnostic}")
            break
    return stages


def fast_repair(groups, pinned, options, progress, directory, on_repair=None):
    attempts = []
    tested = set()
    matches = []

    def check(strategy, detached):
        direct = set(pinned) | detached
        plan = detach_sources(groups, direct)
        key = frozenset(direct)
        if key in tested:
            progress.write(f"LINK SKIP strategy={strategy} partition already tested")
            return None
        tested.add(key)
        progress.link_strategy = strategy
        progress.write(f'LINK ATTEMPT {len(attempts)+1}/4 strategy={strategy} groups={len(plan)} '
                       f'standalone={len(direct)}')
        stages = attempt(plan, direct, options, directory/str(len(attempts)), progress)
        record = dict(strategy=strategy, groups=plan, standalone_sources=sorted(direct), stages=stages)
        attempts.append(record)
        return record

    first = check("original", set())
    last = first
    if not last["stages"][-1]["verified"] and last["stages"][-1]["duplicates"] and not last["stages"][-1].get("repair_blocked"):
        if on_repair:
            on_repair()
        implicated, matches = locate_sources(groups, first["stages"][-1]["duplicates"],
                                               options.get("include_dirs", ()), progress, options.get("jobs", 1))
        owners = definition_owners(matches)
        affected = {p for i in implicated for p in groups[i]}
        if owners:
            last = check("definition-sources", owners) or last
            # A partial repair can expose a different collision. MSBuild names
            # objects using *this attempt's* group indices, which can shift.
            for line in last["stages"][-1].get("duplicates", ()):
                for index in jumbo_indices(line):
                    if index < len(last["groups"]):
                        affected.update(last["groups"][index])
            affected.update(owners)
        for strategy, detached in (("implicated-groups", affected),
                                   ("all-originals", {p for g in groups for p in g})):
            stage = last["stages"][-1]
            if stage["verified"]:
                break
            if stage.get("repair_blocked"):
                break
            if detached:
                last = check(strategy, detached) or last
    ok = last["stages"][-1]["verified"]
    if last["stages"][-1].get("repair_blocked"):
        progress.write("LINK STOP " + last["stages"][-1]["repair_blocked"])
    if not ok and set(last["standalone_sources"]) == {p for g in groups for p in g}:
        progress.write("LINK STOP original sources also failed verification")
    winner = (last["groups"], last["standalone_sources"]) if ok else None
    return dict(verified=ok, selected_attempt=len(attempts)-1 if ok else None,
                configuration=options["configuration"], platform=options["platform"],
                source_matches=matches, attempts=attempts), winner


def verify_partition(groups, pinned, options, repair, progress, *, on_repair=None):
    """Explore diagnosed sides, retaining the smallest successful tested plan."""
    groups=[list(g) for g in groups]
    if repair:
        options = {**options, "repair_inputs": True}
    initial = frozenset()
    queue = [(0, 0, initial)]
    seen = {initial}
    attempts=[]
    winner=None
    selected=None
    duplicate_seen=False
    with tempfile.TemporaryDirectory(prefix="jbh-final-") as tmp:
        if repair and options.get("fast_repair"):
            return fast_repair(groups, pinned, options, progress, Path(tmp), on_repair)
        while queue:
            # Splitting a group into originals cannot reduce the unit count.
            _, _, split = heappop(queue)
            plan=[]
            ids={}
            direct=set(pinned)
            for index,group in enumerate(groups):
                if index in split:
                    plan.extend([p] for p in group)
                    direct.update(group)
                else:
                    ids[len(plan)]=index
                    plan.append(group)
            stages=attempt(plan,direct,options,Path(tmp)/str(len(attempts)),progress)
            attempts.append(dict(groups=plan,standalone_sources=sorted(direct),stages=stages))
            if stages[-1]["verified"]:
                winner=(plan,sorted(direct))
                selected=len(attempts)-1
                break
            diagnostics=stages[-1]["duplicates"]
            if not repair or not diagnostics or stages[-1].get("repair_blocked"):
                continue
            duplicate_seen = True
            if not split:
                if on_repair:
                    on_repair()
                _, matches = locate_sources(groups, diagnostics, options.get("include_dirs", ()),
                                            progress, options.get("jobs", 1))
                owners = definition_owners(matches) - direct
                if owners:
                    fixed = direct | owners
                    targeted = detach_sources(groups, fixed)
                    progress.write(f"LINK ATTEMPT definition-sources standalone={len(fixed)}")
                    stages = attempt(targeted, fixed, options, Path(tmp)/str(len(attempts)), progress)
                    attempts.append(dict(strategy="definition-sources", source_matches=matches, groups=targeted,
                                         standalone_sources=sorted(fixed), stages=stages))
                    if stages[-1]["verified"]:
                        return dict(verified=True, selected_attempt=len(attempts)-1,
                                    configuration=options["configuration"], platform=options["platform"],
                                    source_matches=matches, attempts=attempts), (targeted, sorted(fixed))
            # For a given collision, try each implicated side, then both. Newly
            # exposed collisions are handled by the same monotonic subdivision.
            for line in diagnostics:
                sides=sorted({ids[n] for n in jumbo_indices(line)
                              if n in ids and groups[ids[n]][0] not in direct})
                for size in (1,2):
                    for subset in combinations(sides,size):
                        candidate=split.union(subset)
                        if candidate not in seen:
                            seen.add(candidate)
                            extra_units = sum(len(groups[i]) - 1 for i in candidate)
                            # Keep insertion order for candidates with the same unit count.
                            heappush(queue, (extra_units, len(seen), candidate))
        if repair and duplicate_seen and winner is None:
            # Original non-jumbo baseline also handles diagnostics that omit both object names.
            plan=[[p] for group in groups for p in group]
            direct=sorted(g[0] for g in plan)
            if not any(a["standalone_sources"]==direct for a in attempts):
                stages=attempt(plan,direct,options,Path(tmp)/str(len(attempts)),progress)
                attempts.append(dict(groups=plan,standalone_sources=direct,stages=stages))
                if stages[-1]["verified"]:
                    winner=(plan,direct)
                    selected=len(attempts)-1
        if repair and winner and selected:
            # Recombine originals only inside their original search group. A
            # failing enlarged pair is discarded, and later pairs are still tried.
            plan,direct=winner
            direct=set(direct)
            for group in groups:
                eligible=[p for p in group if p in direct and p not in pinned]
                if len(eligible)<2:
                    continue
                current=[eligible[0]]
                for path in eligible[1:]:
                    expanded=current+[path]
                    candidate=[expanded if g==current else g for g in plan if g!=[path]]
                    fixed=direct.difference(expanded)
                    stages=attempt(candidate,fixed,options,Path(tmp)/str(len(attempts)),progress)
                    attempts.append(dict(groups=candidate,standalone_sources=sorted(fixed),stages=stages))
                    if stages[-1]["verified"]:
                        plan,direct,current=candidate,fixed,expanded
                        selected=len(attempts)-1
                    else:
                        current=[path]
            winner=(plan,sorted(direct))
            # Failed probes may have replaced the on-disk project products.
            if selected!=len(attempts)-1:
                stages=attempt(plan,direct,options,Path(tmp)/str(len(attempts)),progress)
                attempts.append(dict(groups=plan,standalone_sources=sorted(direct),stages=stages))
                selected=len(attempts)-1 if stages[-1]["verified"] else None
                if selected is None:
                    winner=None
    return {"verified":winner is not None,"selected_attempt":selected,"configuration":options["configuration"],"platform":options["platform"],
            "attempts":attempts},winner
