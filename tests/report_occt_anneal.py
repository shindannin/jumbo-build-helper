"""Publish measured OCCT runs; never substitute planned targets for results."""
import argparse
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', nargs='+', type=Path)
    args = parser.parse_args()
    runs = [json.loads(path.read_text()) for path in args.reports]
    validation_path=ROOT/'reports/occt-recorded-predictions.json'
    validation=json.loads(validation_path.read_text()) if validation_path.exists() else {}
    validation_note=''
    if 'positive_timing' in validation:
        timing=validation['positive_timing']
        validation_note=(f"最終チェッカー {validation['helper_revision']} の再検証: 保存した失敗{validation['false_pass_cases']}件中{validation['detected_failures']}件を検出、"
            f"成功{validation['positive_groups']}グループ中{validation['correct_positive_groups']}グループを成功と判定。全ケースを実コンパイルで再確認。"
            f"同じ成功グループの平均は簡易判定{timing['quick_mean_ms']:.2f}ms、実コンパイル{timing['compile_mean_seconds']:.3f}秒。索引準備後の比較で、コンパイルは8並列の各ジョブ時間。")
    rows, failures = [], []
    for report in runs:
        result = report['result']
        assert result['verified'] and all(r['status']=='pass' for r in report['final_recheck'])
        n = len(report['sources'])
        rows.append([n, ', '.join(report['kits']), report['cache_hits'],
                     f"{report['preparation_wall_seconds']:.2f}", f"{report['index_seconds']:.2f}",
                     report['all_in_one']['status'], result['best_group_count'],
                     f"{n/result['best_group_count']:.2f}", result['stats']['attempted'],
                     result['stats']['accepted_worse'], f"{result['quick_seconds']:.3f}",
                     result['stats']['quick_calls'], result['compile_calls'], result['false_pass_count'],
                     result['peak_active_compiles'], f"{result['search_seconds']:.2f}",
                     f"{result['drain_seconds']:.2f}", f"{report['wall_seconds']:.2f}",
                     f"{1000*result['quick_seconds']/max(1,result['stats']['quick_calls']):.3f}",
                     f"{min(r['seconds'] for r in report['final_recheck']):.2f}–{max(r['seconds'] for r in report['final_recheck']):.2f}",
                     f"{report['cache_load_seconds']:.2f}" if 'cache_load_seconds' in report else '個別未計測',
                     report.get('helper_revision','未記録')])
        logfile = result.get('failure_log')
        if logfile and Path(logfile).exists():
            for line in Path(logfile).open():
                record = json.loads(line)
                failures.append({'size':n,'sources':record['sources'],'actual':record['actual'],
                                 'prediction':record['prediction']})
    headers = ['ソース数','対象ターゲット','解析キャッシュ再利用数','初回解析 秒','索引 秒',
               '全体合体の実コンパイル','最良グループ数','削減倍率','近傍試行数','悪化受理数',
               '簡易判定 合計秒','簡易判定回数','探索の確認コンパイル回数（単独確認込み）','見逃し数','最大同時コンパイル数',
               '探索 秒','探索後の確認待ち 秒','全体 秒','簡易判定 平均ms','最終グループの再コンパイル 秒（範囲）',
               'キャッシュ読込 秒','探索時の実装コミット']
    headers[3]='今回の解析・共有処理 秒（キャッシュ読込は全体時間に含む）'
    note = ('Open CASCADE Technology 7.8.1の固定コミット '
            'bd2a789f15235755ce4d1a3b07379a2e062fdc2e。既存ターゲットのPACKAGESに含まれる'
            '全.cxxを使い、上流ソースを改変していない。単独グループから焼きなましを開始し、'
            '評価値はグループ数のみ。確認済みベストを更新しうる候補を8並列で実コンパイルし、'
            '最終出力を別途再コンパイルした。リンク・実行の検証ではない。'
            '解析キャッシュ再利用を明記し、温まった解析を初回解析の速度とは比較しない。'
            'コンパイル条件はClang、C++17、-O0、単一の共有インクルード環境。')
    for report in runs:
        if 'cold_analysis_reference' in report:
            cold=report['cold_analysis_reference']
            if cold.get('staged'):
                note += f" {cold['source_count']}ファイルの初回解析は段階的に実施し、最初の339ファイルと残り847ファイルの解析時間の合計は{cold['seconds']:.2f}秒だった。一度の全件コールド実行の測定値ではない。"
            else:
                note += f" {cold['source_count']}ファイルの最初のキャッシュなし解析には別途{cold['seconds']:.2f}秒かかった。"
    note += ' 簡易判定平均と最終再コンパイルの範囲は異なる候補集合の測定であり、比率を同一ケースの高速化率とは解釈しない。'
    note += ' 各探索時の実装コミットを表に記録した。探索後に加えた判定改善の検証はCHECKER_REGRESSION_RESULTS.mdを参照。'
    text = '# Open CASCADE 実コードでの焼きなまし\n\n' + note + '\n\n'
    text += '|項目|' + '|'.join(str(row[0])+'ファイル' for row in rows) + '|\n'
    text += '|---|' + '|'.join('---' for _ in rows) + '|\n'
    for i, header in enumerate(headers):
        text += '|'+header+'|'+'|'.join(str(row[i]) for row in rows)+'|\n'
    text += '\n全出力グループの再コンパイルは成功。削減倍率はソース数÷最良グループ数。\n'
    if validation_note:text += '\n'+validation_note+'\n'
    for report in runs:
        result = report['result']
        text += f"\n{len(report['sources'])}ファイルの確認済みベスト履歴: " + ' → '.join(str(e['groups']) for e in result['trajectory']) + '\n'
    text += '\n再現手順は `tests/run_occt_anneal.py --help` と `tests/OCCT_REPRODUCTION.md` を参照。\n'
    (ROOT/'tests/OCCT_RESULTS.md').write_text(text)
    (ROOT/'reports/occt-anneal.json').write_text(json.dumps(runs,indent=2))
    body = '<h1>Open CASCADE：実コードのジャンボ分割</h1><p>'+html.escape(note)+'</p><table>'
    body += '<tr><th>項目</th>'+''.join(f'<th>{row[0]}ファイル</th>' for row in rows)+'</tr>'
    for i, header in enumerate(headers):
        body += '<tr><th>'+html.escape(header)+'</th>'+''.join('<td>'+html.escape(str(row[i]))+'</td>' for row in rows)+'</tr>'
    body += '</table>'
    if validation_note:body += '<h2>判定改善後の再検証</h2><p>'+html.escape(validation_note)+'</p>'
    body += '<h2>実際に衝突する対照ケース</h2>'
    for report in runs:
        body += '<details><summary>'+str(len(report['sources']))+'ファイルの一括合体</summary><pre>'+html.escape(report['all_in_one']['diagnostics'])+'</pre></details>'
    body += '<h2>実コンパイル確認済みの最終分割</h2>'
    for report in runs:
        body += f'<h3>{len(report["sources"])}ファイル</h3>'
        for number,group in enumerate(report['result']['best_groups'],1):
            body += f'<details><summary>グループ{number}：{len(group)}ファイル（インクルード順）</summary><ol>'
            for path in group:
                relative=path.split('/src/',1)[-1]
                url=f'https://github.com/Open-Cascade-SAS/OCCT/blob/{report["revision"]}/src/{relative}'
                body += f'<li><a href="{html.escape(url,quote=True)}">{html.escape(relative)}</a></li>'
            body += '</ol></details>'
    body += '<h2>簡易成功・コンパイル失敗の記録</h2>'
    for i, failure in enumerate(failures,1):
        body += f'<details><summary>ケース{i}（{len(failure["sources"])}ファイル）</summary><pre>' + html.escape('\n'.join(failure['sources'])+'\n\n'+failure['actual']['diagnostics'])+'</pre></details>'
    (ROOT/'reports/occt-anneal.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>OCCT Jumbo Build実験</title><style>body{font:16px sans-serif;max-width:1200px;margin:32px auto;padding:16px;line-height:1.7}table{border-collapse:collapse}th,td{padding:6px 14px;border:1px solid #ccc;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}details{margin:16px 0}</style>'+body+'</html>')


if __name__ == '__main__':
    main()
