"""Save measured fast-mode evidence; never hide failed predictions."""
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[1]
external=json.loads((ROOT/'out/external-fast.json').read_text())
synthetic=json.loads((ROOT/'out/differential-fast.json').read_text())
rows=[r for p in external['projects'] for r in p['cases']]
assert len(rows)==74, 'external run incomplete'
assert all(not p['errors'] for p in external['projects'])
ratios=[r['prediction']['elapsed_seconds']/r['compiler']['seconds'] for r in rows]
prep=sum(v['seconds'] for p in external['projects'] for v in p['profiles'])
index=sum(p['index_seconds'] for p in external['projects'])
for p in external['projects']:
 for r in p['cases']:
  r.pop('profile_prediction',None)
  r['prediction']['reason_count']=len(r['prediction']['reasons'])
  r['prediction']['reasons']=r['prediction']['reasons'][:12]
external['timing']={'preparation_seconds':prep,'index_seconds':index,'slower_cases':sum(r>1 for r in ratios),
 'above_one_percent_cases':sum(r>0.01 for r in ratios),'max_ratio':max(ratios)}
(ROOT/'reports/external-fast-results.json').write_text(json.dumps(external,indent=2,ensure_ascii=False))
(ROOT/'reports/synthetic-fast-summary.json').write_text(json.dumps({'summary': synthetic['summary'], 'mismatches': [r for r in synthetic['cases'] if r['prediction']['status'] != r['compiler']['status']]},indent=2))
s=external['summary'];a=synthetic['summary']
lines=['# コンパイラを起動しない高速評価の測定', '',
 '判定方法：初回のClang解析後にソース固有の宣言・非修飾参照・マクロ情報を索引化し、候補ごとに順序付きペアの衝突と干渉を照合する。ペア結果を再利用する。各問い合わせでコンパイラが起動しないことをモックで検査している。', '',
 '## 実コード', '', '| 実コンパイル | 一致 | 誤判定 | 不明 |', '| --- | ---: | ---: | ---: |']
for actual,label in [('pass','成功'),('fail','失敗')]:
 c=s['actual'][actual];lines.append(f"| {label} | {c['match']} | {c['wrong']} | {c['unknown']} |")
lines+=['', '| プロジェクト | 一致 | 誤判定 | 不明 |', '| --- | ---: | ---: | ---: |']
for p in external['projects']:
 t=p['summary'];lines.append(f"| {p['name']} | {t['matches']} | {t['wrong']} | {t['unknown']} |")
lines+=['', '## 速度', '',
 f"- 候補74回の判定合計：{s['checker_seconds']:.6f}秒、平均{s['checker_seconds']/74*1000:.3f}ms。",
 f"- 通常コンパイル合計：{s['compiler_seconds']:.3f}秒、平均{s['compiler_seconds']/74:.3f}秒。",
 f"- 最も遅いケースの判定時間／通常コンパイル時間：{max(ratios)*100:.3f}%。",
 f"- 通常コンパイルより遅いケース：{sum(r>1 for r in ratios)}件。1/100の目標を超えるケース：{sum(r>0.01 for r in ratios)}件。",
 f"- 初回Clang解析：{prep:.3f}秒。索引生成：{index:.3f}秒。",
 f"- 初回解析・索引を含む判定側合計：{prep+index+s['checker_seconds']:.3f}秒。", '',
 '各ケース1回の計測であり、実行環境や同時実行の影響を受ける。判定時間には初めて現れたペアの照合と既出ペアの再利用が混在し、同じグループ結果を丸ごと再利用してはいない。通常コンパイル側も同一グループを再試行していない。初回コストは別計上し、上に総額も示している。少数候補だけの場合は初回コストを回収できない。', '',
 '## 人工ケースで残る誤判定', '',
 f"268通り中、一致{a['matches']}、誤った成功予測{a['false_pass']}、誤った失敗予測{a['false_fail']}、不明{a['unknown']}。",
 '', '主な未対応はマクロによる構文変更、テンプレート、ヘッダー内の衝突、完全な名前探索、型別名。実コード74通りの結果は汎用的な正確性の証明ではない。失敗判定も近似なので、探索の強いペナルティとして使い、永久除外には使わない。', '',
 '初回解析の抽出情報は現在、主にDeclRefExprによる非修飾の値・関数参照であり、全ての型参照や依存名を表現していない。ファイルの静的なマクロ走査も完全なプリプロセッサ状態解析ではない。', '',
 '## 再現', '',
 '`tests/EXTERNAL_RESULTS.md` の外部検証コマンドに `--fast --report out/external-fast.json` を追加する。', '',
 '```sh', 'python3 tests/run_differential.py --fast --report out/differential-fast.json', 'python3 tests/summarize_fast.py', '```', '',
 '人工ケースの比較コマンドは誤判定があるため終了コード1になる。未実行や例外ではなく、測定された不一致を示す。', '',
 '焼きなまし探索自体は未実装。`FastChecker.move()` は移動した1ファイルに接するペアだけを更新するスコアAPIで、最良候補の実コンパイル・探索戦略は呼び出し側に残る。', '']
(ROOT/'tests/FAST_RESULTS.md').write_text('\n'.join(lines))
print('\n'.join(lines[:30]))
