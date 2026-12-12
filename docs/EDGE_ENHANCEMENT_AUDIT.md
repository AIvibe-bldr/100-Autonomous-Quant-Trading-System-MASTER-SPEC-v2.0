# Edge Enhancement V2.0 — Phase 0 監査レポート（指示書 第24章の17項目）

作成: 2026-12-12 ／ 対象指示書: 「Edge Discovery & Profitability Enhancement V2.0」（運用者が提出）／ 状態: **監査のみ。実装は始めていない。承認待ち（§18）**

方法: ①`docs/MASTER_SPEC.md` の実装状況の監査（2026-11-07〜11-10）②`services/` `packages/` の実コード（クラス・関数の一覧と、他モジュールからの参照）
③テストの有無。**配線の判定は、静的な参照の調査で、実行時の確認ではない**。「実装済み」は「コードとテストがある」ことで、**実データでの有効性の証明ではない**（§1 の「検証」の列で区別した）。
規模: `services/` 110ファイル 約1.26万行、`packages/` 33ファイル 約0.39万行、テスト 87ファイル 約1.3万行。全テスト通過（2026-12-12、Linux）。

## 0. 要約
1. **収益性の証拠は、ゼロ**。実 LLM の実行は 1 日分（発注なし）、ペーパー口座での検証は未開始。Edge は、まだ 1 つも発見・検証されていない。指示書の「実資金で検証されなければ、収益性は未証明」に従い、**現在の状態は「未証明」**。
2. 指示書の34機能の分類: **IMPLEMENTED 18 ／ PARTIAL 12 ／ SPEC_ONLY 1 ／ MISSING 3 ／ DUPLICATED・BROKEN 0**（§1）。
3. **指示書の Phase 1（基盤の完成）が、まだ終わっていない**。ランナーを実ブローカーで動かす配線、起動時の照合、小数株の GTC 損切り（INV-15）の実測。これは、すでに合意済みの計画（運用者の「1と2」）そのもの。**研究系の新機能（Phase 3 以降）より先に、ここを完成させる**（指示書 §21 の原則どおり）。
4. 指示書が「既存」と書く **Target Proximity Neutrality / 100X モード / Challenge Cycle / Fundamental Inflection Engine は、この名前では存在しない**（§2）。原則そのものは別の形で入っている。
5. **統計検証の道具が、最小限**。Deflated Sharpe、PBO、Purged CV／Embargo、FDR、ブロック・ブートストラップ、Locked Holdout は、**いずれも無い**（§4）。
6. **資本 10万円（約670ドル）では、研究費用が運用利益を上回りやすい**。新しい有料データは、Edge の証拠が出るまで契約しない方針を提案する（§9・§10）。
7. 承認が要る事項は §18。

## 1. 既存機能の実装状況（指示書 第1章の34機能）
凡例: **実装**＝IMPLEMENTED/PARTIAL/SPEC_ONLY/MISSING。**検証**＝ユニットテストの有無と、実データでの確認の状況。

| # | 機能 | 実装 | 実体（ファイル） | 配線 | 検証・備考 |
|---|---|---|---|---|---|
| 1 | Market Data Engine | IMPLEMENTED | `services/market_data/*`（Alpaca 日足・気配・イベント、EDGAR、Universe） | 済 | テストあり。実データは数日分。気配は無料プランで IEX のみ |
| 2 | Quant Scanner | IMPLEMENTED | `services/quant/scanner.py`（80行。単純なファンネル） | 済 | テストあり。高度な特徴量は無い |
| 3 | News Engine | IMPLEMENTED | `services/news/*` | 済 | 方向・影響度は**キーワード推定**。注入検出あり |
| 4 | Institutional Flow Engine | PARTIAL | `services/institutional/*` | 済 | 無料で得られる範囲のみ（出来高の異常＋13D/13G の事実）。**資金フローの実データは無い** |
| 5 | Opportunity Engine | MISSING | （無い）候補は scanner→pipeline の流れのみ | — | 機会どうしの比較・順位付けは無い |
| 6 | Alpha Factory | PARTIAL | `services/alpha_factory/factory.py`（手書きの2つの alpha、Judge、Champion/Challenger） | 済（シャドー） | **仮説の生成・探索の仕組みは無い** |
| 7 | Builder AI | SPEC_ONLY | 仕様書の記述のみ | — | 実装なし |
| 8 | Judge AI | PARTIAL | `AlphaJudge`（**決定論のコードで、AI ではない**） | 済（シャドー） | 基本の検証のみ（§4） |
| 9 | Pruner AI | PARTIAL | `pdca/shadow.py` の `AblationEngine.removable_candidates`、`feature_manager` の `retire()`（人の承認が必要） | 済 | AI ではない。推奨のみ |
| 10 | Revival Engine | PARTIAL | `feature_manager/store.py` の状態遷移 | 一部 | 自動の再検証は無い |
| 11 | Decision AI | IMPLEMENTED | `services/decision/claude_adapters.py` `openai_adapters.py`＋モック | 済 | 実 LLM は 1 日分のみ |
| 12 | Skeptic AI | IMPLEMENTED | 同上 | 済 | 同上 |
| 13 | Pre-Trade Audit AI | IMPLEMENTED | `services/decision/audit.py` | 済 | テストあり（INV-16〜20） |
| 14 | Master Risk Controller | IMPLEMENTED | `services/risk/master_controller.py`（決定論・AI禁止） | 済 | **最も厚くテストされている** |
| 15 | Loss Control Engine | IMPLEMENTED | `services/loss_control/engine.py`（ATR 損切り、保護ストップ GTC 必須） | 済 | 小数株の GTC は Alpaca で未確認 |
| 16 | Exit Optimizer | PARTIAL | `pdca/exit_optimizer.py`（損切りの採点と提案。RESEARCH 止まり） | 済（観測） | 売却戦略の探索は無い |
| 17 | Execution Engine | IMPLEMENTED | `services/execution/*` | 済（模擬ブローカー） | **実ブローカーへの配線は未実装**（アダプタは作成済み・未配線） |
| 18 | Market Regime Engine | IMPLEMENTED | `services/regime/engine.py`（ルールベースの分類） | 済 | 単純なルール。学習はしない |
| 19 | Fundamental Inflection Engine | MISSING | （無い）決算日の推定のみ | — | |
| 20 | Capital Cell Architecture | PARTIAL | `services/capital_cells/*`（案A: 観測のみのミラーを配線） | 案Aのみ | 案B・C は未承認 |
| 21 | Capital Allocation Governor | IMPLEMENTED | `capital_cells/allocation_governor.py` | **未配線** | モジュールとテストのみ |
| 22 | Edge Lineage Registry | PARTIAL | `capital_cells/correlation.py`（重なりの入力のみ） | 未配線 | レジストリ（記録簿）は無い |
| 23 | Opportunity Breadth Engine | IMPLEMENTED | `capital_cells/breadth.py` | **未配線** | モジュールとテストのみ |
| 24 | Alpha Decay Engine | MISSING | 部品として `FeatureStore.evaluate_drift`（特徴量の劣化）のみ | — | |
| 25 | Shadow Portfolio | IMPLEMENTED | `pdca/shadow.py` ＋ `shadow_observer.py` | 済 | **引け値ベースの仮想保有。コスト無し**（同条件の比較ではない） |
| 26 | Counterfactual Engine | PARTIAL | 見送りの1週間後の追跡（出口・見送りの検証） | 済 | 売却戦略の反実仮想は無い |
| 27 | Feature Center | PARTIAL | `feature_manager/store.py`（保管庫のみ） | 一部 | **画面は無い** |
| 28 | Decision Quality Engine | IMPLEMENTED | `pdca/decision_quality.py`（408行） | 済 | ダッシュボードには出ていない |
| 29 | Profit Attribution Engine | IMPLEMENTED | `pdca/attribution.py`（市場β＝1.0の仮定） | 済 | 単純な分解 |
| 30 | Data ROI Engine | PARTIAL | `cost_manager/engine.py` の `DataRoiEngine` | **未配線** | LLM 費用の記録も未接続 |
| 31 | System Supervisor | IMPLEMENTED | `services/supervisor/*` | 済 | 実機の長期稼働は未確認 |
| 32 | Replay Engine | IMPLEMENTED | `services/quant/replay.py`＋`tests/replay` | 一部 | 限定的 |
| 33 | Red Team Engine | PARTIAL | `tests/chaos/test_failures.py`（テストのみ） | — | エンジンは無い |
| 34 | Daily PDCA | IMPLEMENTED | `pdca/review.py`（日次レビュー） | 済 | 週次・月次は部分的 |

**ダッシュボードが2系統ある**（`apps/web/dashboard.html`＋`apps/api/main.py` と、運用用の `apps/web/ops.html`＋`apps/api/ops.py`）。**DUPLICATED の疑い**。役割の整理を、§18 で相談する。

## 2. 指示書との重複と、食い違い
**重複（既存を拡張する）**: Research Registry→`packages/common/experiments.py`／False Edge Detector→`AlphaJudge`＋`packages/strategy_sdk/validation.py`／Edge Half-Life→`FeatureStore.evaluate_drift`＋`regime`／Adaptive Exit→`exit_optimizer`＋`loss_control`／Failure Intelligence→`decision_quality`＋`post_trade`＋`audit_log`（near-miss）／Research Budget→`cost_manager`＋`packages/common/llm_usage.py`／Simplicity Benchmark→`pdca/shadow.py`（`QUANT_ONLY` と `BENCHMARK` は既存）／UI→`ops.html`。

**指示書が「既存」と書くが、この名前では存在しないもの**（原則は別の形である）:
- *Target Proximity Neutrality*: 名前では無し。ただし原則は入っている（`docs/MASTER_SPEC.md` ISSUE-3「PDCA は Risk 入力を持たない」、`packages/schemas/capital_cell.py` の注記）。**「100倍への接近でリスクが変わらない」ことを直接確認するテストは、無い**（§14）。
- *100X モード / Challenge Cycle*: 無い。`ledger.py` に「チャレンジ終了条件」の導出があるのみ。ダッシュボードに `progress_to_100x`（表示のみ）。
- *Fundamental Inflection Engine / Market Reaction*: 無い。

**確認が要る食い違い**: 指示書は「累積損失のみを理由に永久停止しない」とする。現在の合意（`docs/paper_live_gate.md`）の最大ドローダウン 10% は**昇格の基準と段階を下げる条件**であり、永久停止ではない。両立すると解釈しているが、運用者の確認を求める（§18）。

## 3. 新規実装が必要な機能
Research Registry（記録簿）／Research Manager（キュー・予算・重複防止）／False Edge Detector の統計部品（§4）／Locked Holdout の管理（アクセス履歴付き）／Adversarial Backtest／Market Inefficiency Radar／Explosion Predictor（ラベル・特徴量・校正）／Market Reaction Engine／Opportunity Ranking／Capital Rotation と Theme Graph／Edge Half-Life／Failure Registry／Research ROI・Budget Governor／Independent Research Auditor／Simplicity Benchmark の単純戦略の追加／100X Feasibility Engine／画面（Edge Research Center など）。

## 4. 統計検証の現状（指示書 第4章）
**ある**: 訓練・検証・テストの分割、ウォークフォワードの窓、パラメーターの感度、モンテカルロ（取引リターンのシャッフル）の p 値、ボンフェローニ補正（`packages/strategy_sdk/validation.py`）。
**無い**: Deflated Sharpe Ratio、Probability of Backtest Overfitting、FDR 制御、Purged CV／Embargo、ブロック・ブートストラップ、Locked Holdout（隔離とアクセス履歴）、生存者バイアス検出、先読み検出、データ・スヌーピング検出、**Adversarial Backtest**（約定・遅延・障害を悪化させる検証。`quant/backtest.py` の `MicrostructureSimulator` が土台になる）。
注意: 現在の対象銘柄は**手書きの約20銘柄**で、**現在の大型株に偏っている**（生存者バイアスの源）。全研究の前提として、先に対処が要る。

## 5. 拡張すべき既存機能
`AlphaJudge`／`strategy_sdk/validation.py`／`ExperimentRegistry`／`FeatureStore`／`pdca/shadow.py`／`exit_optimizer.py`／`decision_quality.py`／`cost_manager`＋`llm_usage`／`ops.html`・`ops.py`（**読み取り専用を維持**）／`quant/backtest.py`。

## 6. 不要・後回しにすべき機能
- **12の研究エージェントを、別々の LLM プロセスとして常時稼働**（指示書も不要と明記）。キューとスケジューラーで足りる。
- **Capital Cell 案B・C、Allocation Governor の配線**: 検証済みの独立 Edge が無い間は、**早すぎる**。Edge が増えてから。
- **Explosion Predictor を「小型の急騰株」に向ける**こと: 資本 670ドルでは、流動性・値動きの操作・スプレッドの影響が大きく、**研究の対象にしても、実運用の候補にしにくい**。研究ラベルとして、先に大型・中型株で校正を試す。
- Theme Graph（グラフ構造）は、**データの無い間は、手書きの小さな表**で足りる。

## 7. 発見された重大な問題
1. **収益性の証拠が無い**（§0-1）。
2. **Phase 1 が未完**: 実ブローカーの配線と照合、起動時の整合性、**小数株の GTC 損切り（INV-15）の実測が未実施**。
3. **ペーパー口座が 10 万ドルで、システムの初期資金（約 670 ドル）と食い違う**（照合が不一致で停止する）。
4. **資本が小さい**: 段階 1・2（5%・10%）では、**買える数が 0 株**になり、注文が出ない可能性。整数株だけだと、買える銘柄が減る。
5. **生存者バイアス**（§4）。
6. **LLM の先読み**: 過去データを LLM に判断させる研究は、モデルが学習済みの将来情報を使う可能性があり、**LLM を含む判断は、過去データで検証できない**。ペーパーの前向き検証（実時間）でしか、確かめられない。再現性（Replay）も、LLM の出力は、毎回同じにならない。
7. **LLM 費用の上限は、プロセス単位のみ**（日次・月次の予算管理は無い）。
8. **Paper の約定は現実と違う**: Alpaca のペーパーの約定は、市場への影響を含まず、気配も IEX のみ。**ペーパーで利益が出ても、実資金で再現するとは限らない**。
9. 指示書の「100倍」は、現物のみで、年間では、**極めて低い確率**（`MASTER_SPEC.md` ISSUE-3）。100X Feasibility Engine は、データが足りなければ **INSUFFICIENT_DATA を出し続ける**ことになる。これは正しい動作で、故障ではない。

## 8. 必要なデータソース
| 用途 | 現在 | 追加で必要 | 費用の区分 |
|---|---|---|---|
| 価格（日足） | Alpaca（SIP、無料） | 上場廃止銘柄を含む履歴（生存者バイアス対策） | **有料の可能性（未確認）** |
| 気配・板 | IEX のみ（無料） | SIP の気配、注文の偏り（板情報） | 有料（未確認） |
| ニュース | Alpaca（Benzinga） | 長期の履歴 | 要確認 |
| 決算・財務 | EDGAR（決算日の推定、8-K、Form 4、13D/G） | EDGAR の財務データ（XBRL）、**予想値（コンセンサス）** | XBRL は無料、**予想値は有料** |
| 空売り残高・日数 | 無し | FINRA の公表データ（隔週・遅れあり） | 無料（遅れが大きい） |
| 機関投資家 | 13D/G の事実のみ | 13F（四半期・45日遅れ）、実際の資金フロー | 13F は無料、フローは有料 |
| 指数の入れ替え、アナリスト修正、ETF フロー | 無し | 各種 | 多くが有料（未確認） |

## 9. データ取得費用の見積もり
**現時点で、確かな金額は出せない**（各社の公式の料金表を、私は確認していない）。方針の提案:
- **新規の有料データは、無料データで Edge の証拠が出るまで、契約しない。** 資本 10万円（約670ドル）に対して、**月 100ドルのデータ費用は、年 1,200 ドル（資本の約 1.8 倍）**で、運用益では、まかなえない。
- 契約を検討するときは、1 件ずつ、金額・期間・解約条件を確認して、運用者の承認を得る（指示書 13.3 と一致）。

## 10. AI 利用費用の見積もり
- **実測値**: 2026-11-09 の実 LLM 1 回の実行（スキャン20→候補4→Decision 1→Skeptic）で **$0.133**。同じ規模が毎日なら、**60営業日で約 $8**（候補がある日だけ）。
- **研究の LLM 費用は、実測が無い**。仮説の生成だけに LLM を使い、数値計算・検定は Python（指示書 3.3）にすれば、抑えられる。
- **提案**: ペーパー期間中の研究用の LLM 予算は、**月 20 ドル以内**を初期の上限とする（資本の約 3%／月に相当し、**これでも大きい**）。上限の引き上げは、運用者の承認が必要（指示書 13.3）。**運用者の決定を求める**（§18）。

## 11. 必要なデータベースの変更
外部の DB は導入しない。**既存の追記専用の SQLite**（`packages/common/durable_store.py` と同じ作り）に、次を追加する案: research_registry、hypothesis_log、holdout_access_log、failure_registry、research_cost_ledger。状態ディレクトリに置き、`scripts/backup_state.py` の対象に入る。

## 12. API の変更
**読み取り専用を維持**（書き込み・操作の経路は、足さない）。`/api/research` `/api/opportunities` `/api/audit` などの読み取りのみ。承認や設定変更は、CLI（既存の方式）。

## 13. 変更対象ファイル（案。実装前報告で確定する）
新規: `services/research/`（registry、manager、budget）、`services/validation/`（false_edge、holdout、adversarial）、`services/pdca/`（failure、edge_halflife）、`services/opportunity/ranking.py`。拡張: §5 の既存ファイル。いずれも CLAUDE.md §23 の実装前報告の対象。

## 14. テスト計画（指示書 第22章の21項目との対応）
- **既存で確認できるもの**: 注文の重複防止（INV-7）、レバレッジ・空売りの禁止（`risk_config`）、AI から Broker に届かない（INV-6）、AI にリスク制約を変更できない、ニュースの注入対策、環境の分離（`environment.py`）、AI 障害時の安全側（`tests/chaos`）。
- **未作成**: 「100倍への接近でリスクが変わらない」／将来データの混入／上場廃止・分割の扱い／同一仮説の重複研究／多重検定数の過小評価／Holdout の不正アクセス／未検証戦略の昇格防止／API 費用の上限超過／不十分なデータから精密な確率を作らない／急騰銘柄のみの偏った学習／劣化と確率的損失の区別、ほか。
- 種類: Unit、Integration、Replay、Failure Scenario。**実行していないテストを、成功として報告しない**。

## 15. 実装優先順位（指示書 第21章に沿う）
| Phase | 内容 | 状態・方針 |
|---|---|---|
| 0 | 監査 | **本書** |
| 1 | 基盤の完成 | **最優先・進行中**: ①Alpaca ペーパーでの GTC 損切りの実測 ②小数株の方針 ③ランナーの配線と起動時の照合 ④Linux サーバーでの常時稼働 ⑤PIT・リプレイの確認 |
| 2 | 検証能力 | Research Registry、False Edge Detector の部品、Locked Holdout、Adversarial Backtest、Independent Auditor、Simplicity Benchmark |
| 3 | 研究能力 | Research Manager、Budget Governor（**予算の承認が前提**） |
| 4 | 新規 Edge の探索 | Radar、Explosion、Market Reaction、Capital Rotation（**Phase 2 の道具ができてから**） |
| 5〜6 | 収益効率・継続改善 | Opportunity Ranking、Adaptive Exit、Edge Half-Life、Failure Intelligence、100X Feasibility、UI |

**Phase 2 より前に、Phase 3 以降の研究機能を作らない**（検証の道具が無いまま、偽の Edge を大量に生み出すため）。

## 16. 実装上の制約
CLAUDE.md（責務分離、一方向の依存、AI は発注・リスク変更をできない、ダッシュボードは読み取り専用、外部読み込みなし）／60営業日の検証と資本ランプの合意（`docs/paper_live_gate.md`）／Linux と Windows の CI／LLM 予算／**現物のみ・レバレッジなし・空売りなし**／研究環境に本番のブローカーの認証情報を置かない。

## 17. 収益性の検証を妨げる問題
標本が小さい（60営業日、少数の約定）／対象が約20銘柄に偏る（生存者バイアス）／LLM の出力が再現しない／ペーパーの約定が理想的／気配が IEX のみ（スプレッドの過大評価）／LLM・データ・サーバーの費用が資本に対して大きい／日本の税・為替の扱いが未評価／小資本では、整数株・最小注文の制約で、機会が限られる。→ **ペーパーで良い結果が出ても、「実資金で利益が出る」とは言えない。実資金での確認が済むまで、収益性は未証明**。

## 18. 運用者の承認・判断を求める事項
1. **この Phase 順序**（Phase 1 を先に完成させ、研究機能は、検証の道具のあとに作る）で進めてよいか。
2. **研究用 LLM 予算の初期上限**（提案: 月 20 ドル以内）。
3. **新規の有料データを、Edge の証拠が出るまで契約しない**方針でよいか。
4. **ダッシュボードの 2 系統**（古い `dashboard.html` と運用用 `ops.html`）の整理方針。
5. 指示書の「**累積損失のみを理由に永久停止しない**」と、合意済みの最大ドローダウン 10%（昇格・段階を下げる基準）が、**両立する解釈でよいか**。
6. 指示書が「既存」と書く、**Target Proximity Neutrality / 100X モード / Challenge Cycle** について、新規に定義する（ここでは、原則を**テストで固定**し、表示は参考値とする）ことでよいか。
7. 小数株の方針（Alpaca の GTC 損切りの実測結果しだい）。
