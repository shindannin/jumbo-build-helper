"""Render the full-project experiment snapshot as Markdown and offline HTML."""
import json
from pathlib import Path
from html import escape

ROOT=Path(__file__).resolve().parents[1]
data=json.loads((ROOT/'out/project-experiment/results.json').read_text())
assert len(data['partitions'])==8 and 'summary' in data,'experiment incomplete'
(ROOT/'reports/project-experiment.json').write_text(json.dumps(data,ensure_ascii=False,indent=2))
s=data['summary']
lines=['# yaml-cpp全ソースでのジャンボ分割実験','',
       f"対象：[yaml-cpp 0.8.0](https://github.com/jbeder/yaml-cpp/tree/{data['revision']})。`src/*.cpp` と `src/contrib/*.cpp` の全31ソース。Clang 18、C++17、-O0、-fPIC、静的ライブラリ用マクロ。",'',
       '通常の個別コンパイルで全ファイルが成功することを確認。オブジェクトをテストプログラムとリンクし、YAML読込・出力・再読込・不正入力の例外処理を実行した。上流の全テストスイートは実行していない。','',
       '分割案はチェッカーの判定に関係なく事前に決めた。辞書順と固定seedのシャッフル順を使い、全ファイルをラウンドロビンで8・4・2・1グループへ割り当てる。各案はすべてのソースを一度だけ含む。焼きなましによる探索ではない。','',
       '| 順序 | ジャンボ数 | 予測成功 / 全体 | 実コンパイル成功 / 全体 | 判定合計 | コンパイル合計 | リンク・動作確認 |',
       '| --- | ---: | ---: | ---: | ---: | ---: | --- |']
for p in data['partitions']:
 rows=p['groups'];passed=sum(r['compiler']['status']=='pass' for r in rows);pred=sum(r['prediction']['status']=='pass' for r in rows)
 checked='成功' if p.get('smoke',{} ) and p['smoke']['status']=='pass' else '未実行 / 失敗'
 lines.append(f"| {p['style']} | {p['group_count']} | {pred}/{len(rows)} | {passed}/{len(rows)} | {sum(r['prediction']['elapsed_seconds'] for r in rows)*1000:.2f}ms | {sum(r['compiler']['seconds'] for r in rows):.2f}秒 | {checked} |")
lines+=['','## 判定精度','', '全8案でリンクと簡易動作確認まで成功した。1グループでも成功するため、このプロジェクトと設定では複雑な組み合わせ探索を必要としなかった。失敗例が発生していないので、この実験単独では失敗を検出する性能は評価できない。','',f"合計{s['groups']}グループ：一致{s['matches']}、誤った成功予測{s['false_pass']}、誤った失敗予測{s['false_fail']}。不明を返さない近似評価であり、実コンパイラによる検証が必要。",'',
        '## 時間','',f"- 初回解析・索引生成：{s['preparation_seconds']:.3f}秒。",
        f"- 候補判定合計：{s['prediction_seconds']:.6f}秒、平均{s['prediction_seconds']/s['groups']*1000:.3f}ms。",
        f"- ジャンボのコンパイル合計：{s['compile_seconds']:.3f}秒。",
        f"- 通常の個別コンパイル31ファイル合計：{s['baseline_compile_seconds']:.3f}秒。",'',
        '31ファイルを1グループにした候補の判定は約0.24〜0.36秒で、通常コンパイル約3.3〜3.4秒の約7〜11%。この大きさでは1/100の速度目標を達成していない。全ペアの初回照合と多数のリスク文字列を組み立てる処理が含まれる。今回の8案だけでは約190秒の準備費用を回収できない。','',
        '時間は逐次実行の単発測定。リンクと動作確認、初回解析はコンパイル合計に含めず、解析費用は別掲。並列ビルドの所要時間や最適化ありの性能は測っていない。少数の分割案だけ試すなら、初回解析の費用が利益を上回り得る。','',
        '## 再現','', '```sh','python3 tests/run_project_experiment.py','python3 tests/report_project_experiment.py','```','',
        '取得済みの `.tmp/external/yaml-cpp` が固定コミットで、追跡ファイル未変更であることを検査する。コンパイラは `--compiler` にJSONの引数配列で指定可能（解析用にClangが必要）。GCCヘッダーのパスは環境に合わせて変更する。','',
        '[詳細HTML](../reports/project-experiment.html) · [JSON](../reports/project-experiment.json)','']
(ROOT/'tests/PROJECT_EXPERIMENT.md').write_text('\n'.join(lines))
style=(ROOT/'tests/report_template.html').read_text().split('<style>',1)[1].split('</style>',1)[0]
html=['<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>yaml-cpp 全ソース分割実験</title><style>'+style+'</style><main><h1>yaml-cpp 全31ソースでの分割実験</h1>',
      '<p>8・4・2・1グループ × 辞書順・シャッフル順。各案はライブラリ全体を含みます。初回解析後、候補判定ではコンパイラを起動しません。</p>',
      f"<p>判定一致 {s['matches']}/{s['groups']}。誤った成功予測 {s['false_pass']}、誤った失敗予測 {s['false_fail']}。</p>",
      f"<p>初回準備 {s['preparation_seconds']:.2f}秒 / 候補判定合計 {s['prediction_seconds']:.4f}秒 / 実コンパイル合計 {s['compile_seconds']:.2f}秒。</p>",
      '<p>逐次・最適化なしの単発測定です。焼きなまし探索や上流の全テスト実行は含みません。</p>']
for p in data['partitions']:
 html.append(f"<section class='panel' style='margin:16px 0'><h2>{p['style']} / {p['group_count']}グループ</h2>")
 for i,r in enumerate(p['groups']):
  html.append(f"<details><summary>グループ{i+1} · {len(r['sources'])}ソース · 予測 {r['prediction']['status']} / 実測 {r['compiler']['status']}</summary><pre>{escape(chr(10).join(r['sources']))}</pre><p>判定 {r['prediction']['elapsed_seconds']*1000:.3f}ms / コンパイル {r['compiler']['seconds']:.3f}秒</p><h3>予測理由（先頭のみ）</h3><pre>{escape(chr(10).join(r['prediction']['reasons']))}</pre><h3>コンパイラ診断</h3><pre>{escape(r['compiler']['diagnostics'] or '診断なし')}</pre></details>")
 html.append('<h3>リンク・動作確認</h3><pre>'+escape(json.dumps({k:p.get(k) for k in ['link','smoke']},ensure_ascii=False,indent=2))+'</pre></section>')
html.append('<p><a href="../tests/PROJECT_EXPERIMENT.md">再現手順と測定条件</a> · <a href="project-experiment.json">JSON</a></p></main></html>')
(ROOT/'reports/project-experiment.html').write_text('\n'.join(html))
print('\n'.join(lines[:30]))
