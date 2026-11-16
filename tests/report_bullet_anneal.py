"""Render the 97-source scale experiment without treating it as a collision benchmark."""
import json
from pathlib import Path
from html import escape

ROOT=Path(__file__).resolve().parents[1]
data=json.loads((ROOT/'out/bullet-anneal.json').read_text())
result=data['result'];quick=data['quick_measurements']
assert len(data['sources'])==97
assert all(c['status']=='pass' for c in data['final_recheck'])
assert sorted(Path(p).relative_to(ROOT/'.tmp/external/bullet3/src/BulletCollision').as_posix() for g in result['best_groups'] for p in g)==sorted(data['sources'])
(ROOT/'reports/bullet-anneal.json').write_text(json.dumps(data,indent=2,ensure_ascii=False))
subset=quick['compiled_subset']
wrong_pass=sum(x['prediction']=='pass' and x['actual']=='fail' for x in subset)
rows=[
 ('対象ソース',str(len(data['sources']))),
 ('確認済み最良グループ数',f"97 → {result['best_group_count']}"),
 ('近傍試行数',str(result['stats']['attempted'])),
 ('悪化遷移の受理',str(result['stats']['accepted_worse'])),
 ('高速判定での棄却',str(result['stats']['fast_rejected'])),
 ('改善候補の実コンパイル失敗による棄却',str(result['stats']['compiler_rejected'])),
 ('確認コンパイル回数（初期97回を含む）',str(result['compile_calls'])),
 ('終了理由',result['stop_reason']),
 ('初回Clang解析',f"{data['preparation_seconds']:.3f}秒"),
 ('索引生成',f"{data['index_seconds']:.3f}秒"),
 ('初期97グループの確認',f"{result['baseline_seconds']:.3f}秒"),
 ('探索（確認コンパイルを含む）',f"{result['total_seconds']-result['baseline_seconds']:.3f}秒"),
 ('高速判定の呼び出し',str(quick['calls'])),
 ('高速判定合計',f"{quick['total_seconds']:.6f}秒"),
 ('高速判定中央値',f"{quick['median_seconds']*1000:.3f}ms"),
 ('高速判定最大',f"{quick['max_seconds']*1000:.3f}ms"),
 ('実験全体',f"{data['total_experiment_seconds']:.3f}秒"),
]
conclusion=(f"探索は1グループに到達した。" if result['best_group_count']==1 else f"90秒の探索予算では{result['best_group_count']}グループまでで、既知の1グループ解には到達しなかった。")
lines=['# BulletCollision 97ファイルでの規模実験','',
 f"対象：[Bullet 3.25 / BulletCollision](https://github.com/bulletphysics/bullet3/tree/{data['revision']}/src/BulletCollision)。固定コミット `{data['revision']}`。CMakeの `BulletCollision_SRCS` に列挙された.cppを重複除去した全97ファイル。ソースは変更していない。",'',
 '## 重要な前提','',
 '予備確認で97ファイル全部を一括合体してコンパイル成功したため、この構成では目的値1の解が既知。この結果を探索初期解には渡さず、単独97グループから到達できるかを測った。実用運転なら最初の一括コンパイル成功時点で終了でき、焼きなましは不要。衝突のあるプロジェクトでの性能を示す実験ではない。','',
 conclusion,'',
 '評価値はグループ数のみ、ペナルティなし。高速判定の不正予測は棄却。確認済み最良値を更新する候補のみ実コンパイルし、失敗は不正として棄却する。単独97グループの初期確認と、出力した全グループの独立再確認も行った。','',
 '## 数値','', '| 項目 | 結果 |','| --- | ---: |']
lines += [f'| {label} | {value} |' for label,value in rows]
lines += ['', '固定seed 0、最大100,000試行、探索90秒、確認コンパイル上限500回。探索時間には確認コンパイルを含み、実行中のコンパイル終了まで時間予算を超える場合がある。初回解析・索引生成・初期確認・最終再確認は探索予算外で、上記で別計上した。', '',
          '高速判定の時間は新規グループを照合する呼び出しのみ。同じグループは探索本体のキャッシュを使うので呼び出し回数に含まない。異なるグループでも既出ペアの照合結果は再利用される。最大値と中央値はグループサイズの異なる候補を含む。', '',
          f"実コンパイルまで進んだ高速予測の対応サンプルは{len(subset)}件、そのうち誤った成功予測は{wrong_pass}件。高速判定で棄却した候補を網羅的にコンパイルしていないため、全探索候補の誤判定率は算出できない。一括合体が成功しても、マクロや順序の影響で部分集合・別順序が失敗する可能性はある。",'',
          '## 改善履歴','', ' → '.join(f"{e['groups']}（反復{e['iteration']}）" for e in result['trajectory']), '',
          '## 条件と再現','',
          'Clang 18、C++17、-O0、GCC 13の標準ライブラリヘッダー、共通インクルードパスsrcで実行。オブジェクト生成までの検証で、ライブラリ全体のリンク・実行テストはしていない。', '',
          '```sh','git clone --depth 1 --filter=blob:none --sparse --branch 3.25 https://github.com/bulletphysics/bullet3.git .tmp/external/bullet3','git -C .tmp/external/bullet3 sparse-checkout set src','python3 tests/run_bullet_anneal.py','python3 tests/report_bullet_anneal.py','```','',
          '設定は `--compiler` にJSON引数配列、`--seed` と `--seconds` で変更可能。今回の計測は1seedのみ。最終ジャンボファイルは `out/bullet-best/`、フル結果は `out/bullet-anneal.json` に生成する。','',
          '[HTML](../reports/bullet-anneal.html) · [JSON](../reports/bullet-anneal.json)','']
(ROOT/'tests/BULLET_ANNEAL_RESULTS.md').write_text('\n'.join(lines))
style=(ROOT/'tests/report_template.html').read_text().split('<style>',1)[1].split('</style>',1)[0]
html=['<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BulletCollision 97ファイルの実験</title><style>'+style+'</style><main><h1>BulletCollision 97ファイルでの焼きなまし</h1>',
 '<p>同一ライブラリの全97ソース。全体の一括合体は成功するため、衝突検出の試験ではなく既知の1グループ解への到達と費用を測る実験です。</p><p>'+escape(conclusion)+'</p><section class="panel"><table><thead><tr><th>項目</th><th>結果</th></tr></thead><tbody>']
html += [f'<tr><th>{escape(label)}</th><td>{escape(value)}</td></tr>' for label,value in rows]
html+=['</tbody></table></section><h2>改善履歴</h2><p>'+escape(' → '.join(str(e['groups']) for e in result['trajectory']))+'</p><h2>確認済みの最終分割</h2>']
for i,g in enumerate(result['best_groups']):
 names=[Path(p).relative_to(ROOT/'.tmp/external/bullet3/src/BulletCollision').as_posix() for p in g]
 html.append(f'<details class="panel" style="margin:12px 0"><summary>グループ{i+1} / {len(g)}ファイル / 再コンパイル成功</summary><pre>'+escape('\n'.join(names))+'</pre></details>')
html.append('<p>高速判定で棄却した全候補の正誤は未検証。初期費用を含めた時間は表のとおりで、候補の判定速度だけで総費用の優位性は判断できません。</p><p><a href="../tests/BULLET_ANNEAL_RESULTS.md">条件・再現手順</a> · <a href="bullet-anneal.json">JSON</a></p></main></html>')
(ROOT/'reports/bullet-anneal.html').write_text('\n'.join(html))
print('\n'.join(lines[:38]))
