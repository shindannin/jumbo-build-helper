"""Run the public CLI per OCCT toolkit, archive its output, link and run a consumer (Linux)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time

from run_occt_anneal import KITS, REVISION, ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path, help='new directory on a filesystem with build space')
    args = parser.parse_args()
    source = args.source.resolve()
    out = args.output.resolve()
    revision = subprocess.check_output(['git','-C',source,'rev-parse','HEAD'],text=True).strip()
    if revision != REVISION or subprocess.check_output(['git','-C',source,'status','--porcelain','--untracked-files=no']):
        raise ValueError('expected unmodified OCCT V7_8_1')
    out.mkdir(parents=True)
    inc = out/'include'
    inc.mkdir()
    for p in sorted((source/'src').glob('*/*')):
        if p.suffix in {'.hxx','.lxx','.gxx','.h'} and not (inc/p.name).exists():
            (inc/p.name).symlink_to(p)
    flags = ['-std=c++17','-O0','--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13','-I'+str(inc)]
    compiler = 'clang++-18'
    archive_files = []
    rows = []
    start = time.monotonic()
    for kit in KITS:
        t = time.monotonic()
        directory = out/kit
        directory.mkdir()
        paths = [p for pkg in (source/'src'/kit/'PACKAGES').read_text().split()
                 for p in sorted((source/'src'/pkg).glob('*.cxx'))]
        print(f'{kit}: searching {len(paths)} sources',flush=True)
        config = directory/'config.json'
        config.write_text(json.dumps({'sources':list(map(str,paths)),'compiler':{'kind':'clang',
                                     'executable':compiler,'flags':flags},'timeout_seconds':300}))
        cmd = [sys.executable,'-m','jumbo_helper','--config',str(config),'--checker','compiler',
               '--optimize','--compile-only','--initializer','split','--anneal','on','--search-seconds','3','--jobs','8',
               '--result-file',str(directory/'result.json'),'--output-dir',str(directory/'export'),
               '--log-file',str(directory/'run.log'),'--failure-log',str(directory/'failures.jsonl')]
        with (directory/'console.log').open('w') as log:
            subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=log,check=True)
        result=json.loads((directory/'result.json').read_text())
        compiled=[p for group in result['best_groups'] for p in group]
        assert result['verified'] and sorted(compiled)==sorted(map(str,paths))
        search_time=time.monotonic()-t
        export=directory/'export'
        manifest=json.loads((export/'manifest.json').read_text())
        def compile_one(entry):
            p=export/entry
            obj=directory/(p.stem+'.o')
            subprocess.run([compiler,*flags,'-Werror=macro-redefined','-c',p,'-o',obj],check=True)
            return obj
        with ThreadPoolExecutor(8) as pool:
            objects=list(pool.map(compile_one,manifest['build_inputs']))
        archive=directory/('lib'+kit+'.a')
        subprocess.run(['ar','rcs',archive,*objects],check=True)
        archive_files.append(archive)
        row=dict(toolkit=kit,files=len(paths),groups=len(objects),compiles=result['compile_calls'],
                 fails=sum(c['status']=='fail' for c in result['checks']),peak=result['peak_active_compiles'],
                 neighbors=result['stats']['attempted'],search_and_init_seconds=round(search_time,2),
                 seconds=round(time.monotonic()-t,2))
        rows.append(row)
        print(row,flush=True)
        (out/'rows.json').write_text(json.dumps(rows,indent=2))
    assert sum(r['files'] for r in rows)==1186
    verify_consumers(source,out,flags,compiler,archive_files)
    print('Total seconds:',round(time.monotonic()-start,2),flush=True)


def verify_consumers(source,out,flags,compiler,archive_files):
    # OCCT also ships three C files in these toolkits. Keep them in the original
    # library, compiled as C; they are not part of the 1186 C++ search inputs.
    for kit,archive in zip(KITS,archive_files):
        for pkg in (source/'src'/kit/'PACKAGES').read_text().split():
            for path in sorted((source/'src'/pkg).glob('*.c')):
                obj=archive.parent/(path.name+'.o')
                subprocess.run(['clang-18','-O0','-I'+str(out/'include'),'-c',path,'-o',obj],check=True)
                subprocess.run(['ar','rcs',archive,obj],check=True)
    consumer=out/'consumer.cpp'
    consumer.write_text("""#include <GeomAPI_ProjectPointOnCurve.hxx>
#include <Geom_Line.hxx>
#include <gp_Ax1.hxx>
#include <cmath>
int main() {
    Handle(Geom_Line) line = new Geom_Line(gp_Ax1(gp_Pnt(0,0,0), gp_Dir(1,0,0)));
    GeomAPI_ProjectPointOnCurve projection(gp_Pnt(3,4,0), line);
    return projection.NbPoints() == 1 && std::abs(projection.LowerDistance()-4.0)<1e-9 ? 0 : 1;
}
""")
    subprocess.run([compiler,*flags,consumer,'-Wl,--start-group',*archive_files,'-Wl,--end-group',
                    '-ldl','-lpthread','-o',out/'consumer'],check=True)
    subprocess.run([out/'consumer'],check=True)
    print('Normal consumer: link and projection check passed', flush=True)
    subprocess.run([compiler,*flags,consumer,'-Wl,--whole-archive',*archive_files,'-Wl,--no-whole-archive',
                    '-ldl','-lpthread','-o',out/'consumer-all'],check=True)
    subprocess.run([out/'consumer-all'],check=True)
    print('All-member consumer: link and projection check passed',flush=True)



if __name__=='__main__':
    main()
