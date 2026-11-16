"""Render the pinned Ninja annealing experiment, including actual trajectories."""
import json
from pathlib import Path
from html import escape

ROOT=Path(__file__).resolve().parents[1]
data=json.loads((ROOT/'out/ninja-anneal.json').read_text())
assert len(data['runs'])==3,'run incomplete'
assert all(r['verified'] and all(c['status']=='pass' for c in r['final_recheck']) for r in data['runs'])
(ROOT/'reports/ninja-anneal.json').write_text(json.dumps(data,indent=2,ensure_ascii=False))
lines=['# 衝突するNinjaソースでの焼きなまし実験','',
 f"取得元：[Ninja v1.12.1](https://github.com/ninja-build/ninja/tree/{data['revision']})。固定コミット `{data['revision']}` の未変更ソース8件。",'',
 '対象：'+', '.join('`'+s+'`' for s in data['sources'])+'。','',
 '全ソースは単独コンパイルで成功。対照実験では `build_log.cc + deps_log.cc` と8ソースの全体合体の両方が失敗した。主因は `kFileSignature`・`kCurrentVersion` の名前探索の曖昧さ。','',
 '## 探索条件','',
 '評価値はグループ数のみ。衝突やリスクへのペナルティは使わない。移動・交換・統合・分割・順序変更を等確率で選ぶ。開始温度1.442695、終了温度0.02の指数冷却。20,000反復または30秒、コンパイル上限100回。単独ジャンボの初期確認は探索時間から除外。', '',
 '探索中の候補は高速チェッカーでの暫定的な正当性。予測失敗なら棄却する。確認済み最良グループ数を更新する候補だけ実コンパイルし、失敗なら不正として棄却する。最終出力は全グループが確認済み。さらに独立に再コンパイルした。','',
 '| seed | グループ数 | 試行数 | 同点採用 | 悪化採用 | 高速判定で棄却 | 確認コンパイル | 最終再確認 |',
 '| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |']
for r in data['runs']:
 t=r['stats'];lines.append(f"| {r['seed']} | 8 → {r['best_group_count']} | {t['attempted']} | {t['accepted_equal']} | {t['accepted_worse']} | {t['fast_rejected']} | {r['compile_calls']} | 全グループ成功 |")
lines+=['',f"初回Clang解析（全seedで共用）：{data['preparation_seconds']:.3f}秒。確認コンパイル件数は各seedの初期単独ジャンボ8回を含み、最終再確認は別途行った。",'',
 '## 分割結果と改善履歴','']
for r in data['runs']:
 lines += [f"### seed {r['seed']}",'', '改善履歴：'+' → '.join(f"{e['groups']}個（反復{e['iteration']}）" for e in r['trajectory']),'']
 for i,g in enumerate(r['best_groups']):lines.append(f"- グループ{i+1}："+' → '.join(Path(p).name for p in g))
 lines+=['',f"総時間 {r['total_seconds']:.3f}秒、うち確認コンパイル {r['compile_seconds']:.3f}秒。終了理由 `{r['stop_reason']}`。",'']
lines+=['## この実験で分かること・限界','',
 '実際に衝突するコードから、グループ数だけを目的にしてコンパイルが通る分割を得られた。悪化遷移の採用が記録されており、固定分割やランダム並べ替えだけの実験ではない。', '',
 'この小規模な例では早期に2グループへ到達した。山登りや貪欲法との同条件比較は未実施で、焼きなましの優位性や大規模での効果は未証明。確認済み最良解は2グループだが、全順序を探索しておらず最適性の証明はしていない。Ninja全体のリンク・テストも対象外。高速チェッカーの誤判定で探索可能な解を見逃す可能性は残る。', '',
 '## 再現','', '```sh','python3 tests/run_ninja_anneal.py','python3 tests/report_ninja_anneal.py','```','',
 'Clang 18 / C++17 / -O0、標準C++ヘッダーはGCC 13を指定。固定チェックアウト `.tmp/external/ninja` が必要。CLIで別のプロジェクトを試すには README の `--optimize` を参照。','',
 '[HTML](../reports/ninja-anneal.html) · [JSON](../reports/ninja-anneal.json)','']
(ROOT/'tests/NINJA_ANNEAL_RESULTS.md').write_text('\n'.join(lines))
style=(ROOT/'tests/report_template.html').read_text().split('<style>',1)[1].split('</style>',1)[0]
html=['<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ninja 焼きなまし実験</title><style>'+style+'</style><main><h1>衝突するNinjaソースでの焼きなまし</h1><p>評価値はグループ数だけ。全8ソースの合体はコンパイル失敗。3つのseedで確認済みの分割を探索しました。</p>']
for r in data['runs']:
 t=r['stats']
 html.append(f"<section class='panel' style='margin:16px 0'><h2>seed {r['seed']}：8 → {r['best_group_count']}グループ</h2><p>{t['attempted']}試行 / 悪化採用 {t['accepted_worse']}回 / 確認コンパイル {r['compile_calls']}回</p><p>"+' → '.join(f"{e['groups']}個（反復{e['iteration']}）" for e in r['trajectory'])+'</p>')
 for i,g in enumerate(r['best_groups']):html.append(f"<h3>グループ{i+1} · 再コンパイル成功</h3><pre>"+escape('\n'.join(Path(p).name for p in g))+'</pre>')
 html.append('</section>')
html.append('<section class="panel"><h2>対照実験：実際のコンパイルエラー</h2>')
for c in data['controls']:
 html.append('<details><summary>'+escape(' + '.join(c['sources']))+'：'+c['status']+'</summary><pre>'+escape(c['diagnostics'])+'</pre></details>')
html.append('</section><p>探索状態は高速判定による暫定解。最良解は実コンパイル確認済みです。Ninja全体のビルドや最適性の証明ではありません。</p><p><a href="../tests/NINJA_ANNEAL_RESULTS.md">条件と詳細</a> · <a href="ninja-anneal.json">全記録JSON</a></p></main></html>')
(ROOT/'reports/ninja-anneal.html').write_text('\n'.join(html))
print('\n'.join(lines[:22]))
