"""Publish a compact offline report for real-project comparisons, without vendoring sources."""
from __future__ import annotations
import argparse
from copy import deepcopy
from html import escape
import json
from pathlib import Path

from run_external import summarize
from build_html_report import translated

ROOT = Path(__file__).resolve().parents[1]
LABEL = {'pass': '成功', 'fail': '失敗', 'unknown': '不明', 'match': '一致', 'wrong': '誤判定', 'error': '実行エラー'}


def outcome(row):
    if row['compiler']['status'] not in {'pass', 'fail'}:
        return 'error'
    if row['prediction']['status'] == 'unknown':
        return 'unknown'
    return 'match' if row['prediction']['status'] == row['compiler']['status'] else 'wrong'


def render(data):
    styles = Path(__file__).with_name('report_template.html').read_text().split('<style>', 1)[1].split('</style>', 1)[0]
    totals = data['summary']
    cards = ''.join(f'<div class="stat"><strong>{value}</strong><span>{label}</span></div>' for label, value in [
        ('実プロジェクト', len(data['projects'])), ('実コンパイルした組み合わせ', totals['groups']), ('一致', totals['matches']), ('不明', totals['unknown'])])
    project_rows = []
    cases = []
    for p in data['projects']:
        summary = p['summary']
        url = p['repository'].removesuffix('.git')
        project_rows.append(f'<tr><th scope="row"><a href="{escape(url + "/tree/" + p["commit"])}">{escape(p["name"])}</a> {escape(p["ref"])}</th><td>{len(p["sources"])}</td><td>{summary["actual"]["pass"]["total"]}</td><td>{summary["actual"]["fail"]["total"]}</td><td>{summary["matches"]}</td><td>{summary["wrong"]}</td><td>{summary["unknown"]}</td></tr>')
        for row in p['cases']:
            pred = row['prediction']['status']
            actual = row['compiler']['status']
            result = outcome(row)
            source_links = ''.join(f'<li><a href="{escape(url + "/blob/" + p["commit"] + "/" + source)}" target="_blank" rel="noopener">{escape(source)}</a></li>' for source in row['sources'])
            reasons = ''.join(f'<li><p>{escape(translated(reason))}</p><pre>{escape(reason)}</pre></li>' for reason in row['prediction']['reasons'])
            diagnostic = row['compiler']['diagnostics'] or 'コンパイラからの診断出力はありません。'
            cases.append(f'''<details class="externalcase panel" data-project="{escape(p['name'])}" data-outcome="{result}" data-actual="{actual}">
<summary><span><strong>{escape(p['name'])}</strong> · {escape(' → '.join(Path(source).name for source in row['sources']))}</span><span class="badges"><span class="badge {pred}">予測：{LABEL[pred]}</span> <span class="badge {actual}">実測：{LABEL[actual]}</span> <span class="badge {result}">{LABEL[result]}</span></span></summary>
<h3>合体の順序と取得元</h3><ol>{source_links}</ol><p class="muted">コミット：<code>{p['commit']}</code></p>
<h3>簡易判定の理由（先頭のみ）</h3><p>全{row['prediction']['reason_count']}件のうち先頭{len(row['prediction']['reasons'])}件。標準ライブラリ由来の理由や、共有ヘッダーの重複を疑う診断も含みます。不明なので、これらを確定したコンパイルエラーとは扱いません。</p><ul class="reasons">{reasons}</ul>
<details><summary>実コンパイラの診断</summary><pre>{escape(diagnostic)}</pre></details>
<p class="timing">簡易判定 {row['prediction']['elapsed_seconds']:.4f}秒 / 実コンパイル {row['compiler']['seconds']:.4f}秒</p></details>''')
    matrix_rows = ''.join('<tr><th scope="row">' + LABEL[actual] + '</th>' + ''.join(f'<td>{totals["actual"][actual][key]}</td>' for key in ['match', 'wrong', 'unknown', 'total']) + '</tr>' for actual in ['pass', 'fail'])
    commands = ''.join(f'<details><summary>{escape(p["name"])}のコマンドと初回解析</summary><pre>{escape(json.dumps({"analyzer":p["analyzer"],"compiler":p["compiler"]},indent=2))}</pre><p>単独コンパイル：{len(p["baselines"])}件成功。初回解析合計：{sum(profile["seconds"] for profile in p["profiles"]):.3f}秒。</p></details>' for p in data['projects'])
    conclusion = ('今回の選択範囲では、簡易チェッカーは全組み合わせを不明としました。成功・失敗を予測できた件数は0件で、実コードに対する判定範囲が不足しています。' if totals['unknown'] == totals['groups'] else '不明を含む内訳を下に示します。有限のサンプルでの結果であり、プロジェクト全体への正確性を保証しません。')
    return '''<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Jumbo Build Helper — 実プロジェクト検証</title><style>''' + styles + '''
.externalcase{margin:10px 0}.externalcase>summary{cursor:pointer;display:flex;gap:12px;justify-content:space-between;align-items:center;font-size:14px}.externalcase>summary>span:first-child{overflow-wrap:anywhere}.badges{white-space:nowrap}.externalcase pre{max-height:400px;overflow:auto}.reasons{padding-left:20px}.reasons p{font-size:13px}.reasons pre{font-size:11px}.table-wrap{overflow:auto}main>.panel{margin:18px 0}@media(max-width:760px){.externalcase>summary{display:block}.badges{display:block;margin-top:8px}}
</style></head><body><main><header><div class="eyebrow">JUMBO BUILD HELPER / REAL PROJECTS</div><h1>実際のC++プロジェクトでの検証</h1><p>公開リポジトリのソースを変更せず、同一プロジェクト内で2ファイル・3ファイル・選択ファイル全体を合体。各組み合わせを正順・逆順でコンパイルしました。</p></header><div class="stats">''' + cards + '''</div><section class="panel"><h2>結論</h2><p>''' + conclusion + '''</p><p>誤判定0件だけでは有効性を示しません。<strong>不明は一致件数に含めていません。</strong>各プロジェクトから選んだ一部のソースに対する結果であり、全ソースや本来の全ビルド構成を検証した結果ではありません。</p></section><section class="panel table-wrap"><h2>プロジェクト別の内訳</h2><table><thead><tr><th>プロジェクト</th><th>元ソース</th><th>実測成功</th><th>実測失敗</th><th>一致</th><th>誤判定</th><th>不明</th></tr></thead><tbody>''' + ''.join(project_rows) + '''</tbody></table></section><div class="overview"><section class="panel"><h2>成功・失敗別の内訳</h2><table><thead><tr><th>実コンパイラ</th><th>一致</th><th>誤判定</th><th>不明</th><th>合計</th></tr></thead><tbody>''' + matrix_rows + '''</tbody></table></section><section class="panel"><h2>検証条件</h2><p>Clang 18 / C++17 / Linux。標準C++ライブラリはGCC 13のヘッダーを指定。各ソースの単独コンパイル成功後に、同じ設定で合体を確認しました。</p><p>コンパイルはオブジェクト生成まで。リンク・実行は検証していません。簡易判定中にコンパイラが起動されないことも検査しています。</p></section></div><section class="controls"><div class="fields"><div class="field"><label for="q">プロジェクト・ソース名を検索</label><input id="q" type="search" placeholder="例: Ninja / build_log"></div><div class="field"><label for="actual">実コンパイル</label><select id="actual"><option value="all">すべて</option><option value="pass">成功</option><option value="fail">失敗</option></select></div><div class="field"><label for="outcome">照合結果</label><select id="outcome"><option value="all">すべて</option><option value="unknown">不明</option><option value="match">一致</option><option value="wrong">誤判定</option></select></div></div><p id="count" aria-live="polite"></p></section><section id="cases">''' + ''.join(cases) + '''</section><section class="panel"><h2>再現用の設定</h2>''' + commands + '''</section><footer><a href="cases.html">人工ケースの一覧</a> · <a href="external-results.json">結果のスナップショットJSON</a> · <a href="../tests/EXTERNAL_RESULTS.md">検証メモ</a><p>外部コードの本文は再配布せず、固定コミットの取得元へリンクしています。HTMLは単独で表示でき、リンク先を開く場合のみネットワークを使います。</p></footer></main><script>
const q=document.getElementById('q'),actual=document.getElementById('actual'),outcome=document.getElementById('outcome');
const cases=[...document.querySelectorAll('.externalcase')];
function render(){let shown=0;for(const item of cases){const visible=(!q.value.trim()||item.querySelector('summary').textContent.toLowerCase().includes(q.value.trim().toLowerCase()))&&(actual.value==='all'||item.dataset.actual===actual.value)&&(outcome.value==='all'||item.dataset.outcome===outcome.value);item.hidden=!visible;if(visible)shown++;}document.getElementById('count').textContent=shown+' / '+cases.length+' 通りを表示';}
q.addEventListener('input',render);actual.addEventListener('change',render);outcome.addEventListener('change',render);render();
</script></body></html>'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports',nargs='*',type=Path)
    parser.add_argument('--snapshot',type=Path,default=ROOT/'reports/external-results.json')
    parser.add_argument('--output',type=Path,default=ROOT/'reports/external-cases.html')
    args=parser.parse_args()
    if args.reports:
        projects=[]
        seen=set()
        for file in args.reports:
            report=json.loads(file.read_text())
            for original in report['projects']:
                if original['name'] in seen:
                    raise ValueError('duplicate project: '+original['name'])
                if original['errors']:
                    raise ValueError('project has setup errors: '+original['name'])
                seen.add(original['name'])
                p=deepcopy(original)
                p['summary']=summarize(p['cases'])
                for row in p['cases']:
                    reasons=row['prediction']['reasons']
                    row['prediction']['reason_count']=len(reasons)
                    row['prediction']['reasons']=reasons[:18]
                    row['compiler']['diagnostics']='\n'.join(line.rstrip() for line in row['compiler']['diagnostics'].splitlines())
                projects.append(p)
        data={'projects':projects,'summary':summarize([row for p in projects for row in p['cases']]),
              'note':'Compact snapshot: prediction reasons are limited to the first 18 per group; reason_count records the original count.'}
        args.snapshot.parent.mkdir(parents=True,exist_ok=True)
        args.snapshot.write_text(json.dumps(data,indent=2,ensure_ascii=False))
    else:
        data=json.loads(args.snapshot.read_text())
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(render(data))
    print(json.dumps(data['summary'],indent=2))
    print(args.output)


if __name__=='__main__':
    main()
