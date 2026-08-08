# App Opportunity Scout MVPアーキテクチャ

## 1. このドキュメントの位置づけ

このドキュメントは、[Notionの要件定義](https://app.notion.com/p/3a363c1fa4b38154b76bdae59dd5a17c)と[設計Issue #1](https://github.com/mytysoldier/app-opportunity-scout/issues/1)で確定したMVP設計を、実装時に参照できる形でリポジトリへ保存したものです。

要件を変更する場合は、先にGitHub Issueで理由と影響範囲を合意し、このドキュメントと関連Issueを同じ変更で更新します。

## 2. 目的とMVP範囲

市場で伸びているアプリやテーマを週次で調査し、ユーザープロフィールに合う「次に作るべきアプリ候補」を自動生成します。

MVPは次を実行します。

- Apple公式RSS／iTunes Lookup APIから日本の無料アプリ上位データを取得
- Product Hunt APIから直近7日の投稿を取得
- 市場データを共通形式へ正規化
- OpenAIへ渡すデータをルールベースで最大30件へ選別
- OpenAIで候補を最大5件生成し、根拠付きで採点
- Notionの全候補と完全一致・意味的重複を判定
- 登録基準を満たす上位最大3件をNotionへ追加
- 成功、新規0件、部分失敗、全体失敗をSlackへ通知
- 成長性計算用の週次snapshotと障害調査用Artifactを保存

Scout自体は個人利用・非商用とします。Scoutが提案する候補アプリには、収益化案と収益性の評価を含めます。

## 3. システム構成

### 3.1 実行環境

- Python: 3.13系固定
- dependency management: uv
- build backend: hatchling
- hosting: GitHub Actions
- schedule: 毎週月曜7:17 JST（`17 22 * * 0`）
- UI: なし
- database server: なし
- 通常運用のローカルCLI: なし

`workflow_dispatch`はテストと障害復旧のために残します。バッチの入口は`uv run python -m app_opportunity_scout`とし、Actionsと`workflow_dispatch`で共有します。

### 3.2 依存パッケージ

本番依存:

- `pydantic` v2 / `pydantic-settings`: データ契約と設定検証
- `PyYAML`: `config/profile.yaml`の読み込み
- `httpx`: Apple、Product Hunt、Notion、SlackとのHTTP通信
- `openai`: OpenAI公式Python SDK

開発依存:

- `pytest`
- `pytest-cov`
- `respx`
- `ruff`
- `mypy`
- `types-PyYAML`

外部サービス専用SDKはOpenAI公式SDKだけを使い、Notion、Slack、GraphQLには`httpx`を使用します。MVPでは自動リトライを実装しません。

### 3.3 ディレクトリ構成

```text
src/app_opportunity_scout/
├── __main__.py
├── config.py
├── errors.py
├── pipeline.py
├── domain/
│   ├── models.py
│   ├── scoring.py
│   └── identifiers.py
├── sources/
│   ├── base.py
│   ├── apple.py
│   └── product_hunt.py
├── selection.py
├── history/
│   ├── repository.py
│   └── growth.py
├── ai/
│   ├── client.py
│   ├── schemas.py
│   └── prompts.py
├── notion/
│   ├── client.py
│   ├── registration.py
│   └── duplicates.py
└── notifications/
    └── slack.py

config/profile.yaml
tests/unit/
```

依存方向:

```text
__main__ → pipeline → config / domain / sources / history / ai / notion / notifications
```

- `domain`は外部SDK、HTTP、設定を参照しない
- `pipeline`が処理順、部分失敗、中断を調停する
- Git操作、Artifact upload、Actions concurrencyはworkflowの責務とする

## 4. 設定契約

### 4.1 ユーザープロフィール

`config/profile.yaml`:

```yaml
preferred_platforms: [web]
preferred_technologies: [python]
interests: []
excluded_domains: []
max_mvp_days: 14
existing_apps: []
```

- 全項目必須
- 配列項目は空配列を許可
- `max_mvp_days`は1以上
- 未知のキーは禁止
- 起動時にPydanticで検証し、不正な場合は外部APIを呼ぶ前に終了
- `preferred_technologies`には、候補アプリで使用したい技術を記載
- 秘密情報は含めない

### 4.2 GitHub Actions Secrets

- `OPENAI_API_KEY`
- `PRODUCT_HUNT_TOKEN`
- `NOTION_TOKEN`
- `SLACK_WEBHOOK_URL`

### 4.3 GitHub Actions Variables

- `OPENAI_MODEL`
- `NOTION_DATA_SOURCE_ID`

`OPENAI_MODEL`は必須とし、コード内に既定モデルを持ちません。`GITHUB_TOKEN`にはActionsが自動発行するトークンを使用します。

秘密値はログ、Artifact、snapshot、例外本文へ出力しません。

## 5. 共通インターフェース

```text
MarketSource.fetch(context) -> SourceResult
HistoryRepository.load_before(date) -> tuple[SnapshotV1, ...]
HistoryRepository.save(snapshot) -> Path
CandidateGenerator.generate(profile, items, growth_metrics) -> tuple[EvaluatedCandidate, ...]
NotionCandidateRepository.list_all() -> tuple[ExistingCandidate, ...]
NotionCandidateRepository.ensure_scout_properties() -> None
NotionCandidateRepository.create_selected(requests) -> tuple[CreatedCandidate, ...]
DuplicateAssessor.assess(candidates, existing) -> tuple[DuplicateAssessment, ...]
SlackNotifier.send(report) -> None
WeeklyPipeline.run() -> int
```

外部サービス固有のレスポンスをportの外へ漏らさず、Pydanticモデルへ正規化して返します。

## 6. 市場データ

### 6.1 共通の列挙型

- `MarketSourceName`: `apple | product_hunt`
- `SourceRunStatus`: `success | partial | failed`
- `GrowthState`: `known | unknown`
- `DuplicateDecision`: `duplicate | distinct | uncertain`
- `RunOutcome`: `success | success_no_candidates | partial_success | failed`

### 6.2 MarketItem

| Field | Required | Description |
| --- | --- | --- |
| `source` | Yes | `apple`または`product_hunt` |
| `source_item_id` | Yes | 情報源内の安定ID |
| `title` | Yes | アプリまたは投稿の名前 |
| `summary` | Yes | 取得元の概要 |
| `url` | Yes | 根拠URL |
| `observed_at` | Yes | UTCの取得日時 |
| `published_at` | No | 公開日時 |
| `categories` | Yes | カテゴリ／topic |
| `developer` | No | 開発元 |
| `rank` | No | Apple公式順位 |
| `rating` | No | 評価点 |
| `rating_count` | No | 評価件数 |
| `votes_count` | No | Product Hunt投票数 |
| `comments_count` | No | Product Huntコメント数 |

一意キーは`{source}:{source_item_id}`です。同一取得内の重複は正規化時に排除します。

### 6.3 Apple

- 日本のTop Free 100 RSSを順位の正とする
- iTunes Lookup APIは必ず`country=jp`を指定し、日本ストアの説明、カテゴリ、評価点、評価件数、更新日などを補完する
- RSSまたは一部のLookup補完に失敗した場合は`partial`
- AppleサイトやApp Store画面をスクレイピングしない
- レビュー本文を取得しない
- Appleアプリの独自ランキングを作成・公開しない

### 6.4 Product Hunt

- GraphQL APIから直近7日の投稿を最大50件取得
- votes、comments、topic、published date、URLを使用
- 個人利用・非商用の範囲で利用

一方のsourceが失敗しても、他方が成功していれば処理を継続します。両方失敗した場合は候補を生成しません。

## 7. AI入力前の選別

- 必須データ欠損を除外
- 同一ID、同一タイトルを除外
- `excluded_domains`該当項目を除外
- Appleは公式順位順で最大15件
- Product Huntはvotes、comments、公開日時の順で最大15件
- 同一category／topicは各source最大5件
- 一方が15件未満なら他方から補充
- 合計最大30件
- tie-breakerは`source_item_id`昇順
- 大手企業のアプリは除外せず、個人開発適性の評価で扱う

選別結果には`SelectionReason`を保持し、候補に入った理由を追跡可能にします。

## 8. 週次snapshotと成長性

### 8.1 保存契約

保存パス:

```text
snapshots/YYYY/YYYY-MM-DD.json
```

JSONはUTF-8、`ensure_ascii=false`、2-space indentとし、キーとitemの順序を固定します。

`SnapshotV1`:

- `schema_version: 1`
- `run_id`
- `collected_at`（UTC）
- sourceごとのstatus、取得件数、匿名化済みerror code
- itemごとのsource key、rank、rating、rating count、votes、comments、published date

説明文、画像、AIプロンプト、秘密情報は長期保存しません。同日再実行では同じ日付ファイルを決定的に置換し、比較にはそれより前の成功snapshotを使用します。

アプリの`HistoryRepository`は`SCOUT_DATA_DIR`だけを読み書きします。`scout-data`ブランチの初期作成、checkout、commit、pushはGitHub Actions workflowが担当します。

### 8.2 成長性

`GrowthMetrics`:

- 比較対象にした前週／4週前の日付
- rank delta
- rating count delta
- votes delta
- comments delta
- 継続掲載週数
- 各軸の`known | unknown`

履歴不足は0点ではなく`unknown`とします。不明な採点軸を除いた既知ウェイトだけで総合点を再計算し、既知ウェイトの割合をデータ充足率として記録します。

## 9. OpenAI契約

- OpenAI Responses APIを使用
- 公式Python SDKの`responses.parse(..., text_format=PydanticModel)`を使用
- `store=False`
- `truncation="disabled"`
- tool calling、streamingは使用しない
- OpenAI APIの自動リトライは行わない
- timeoutは120秒

1実行あたりの呼び出しは最大2回です。

1. 最大30件の市場データから候補を最大5件生成・採点
2. Scout候補IDが一致しなかった候補とNotion全候補の意味的重複を一括判定

refusal、incomplete、parsed outputなし、schema不一致、context超過はfatal errorです。Notion全候補をコンテキスト都合で黙って切り捨てません。

AIが返したevidence IDは入力内に存在するものだけを許可します。総合点、データ充足率、登録最低ラインはAIの値を信用せず、アプリ側で再計算します。

### 9.1 CandidateDraft

- `title`
- `problem`
- `target_user`
- `solution_summary`
- `problem_key`
- `audience_key`
- `value_key`
- `recommended_platform`
- `recommended_technologies`
- `mvp_days`
- `evidence_ids`
- `confidence`
- 6つの採点軸
- `monetization_score`
- `monetization_idea`
- `ai_usage_score`
- `ai_usage_idea`

各採点軸は1〜10点で、成長性だけ`unknown`を許可します。

### 9.2 採点

| Axis | Weight |
| --- | ---: |
| 市場需要 | 25 |
| 成長性・トレンド | 20 |
| 競合の弱さ・差別化余地 | 15 |
| 自分利用 | 15 |
| 開発速度 | 15 |
| 学習・発信価値 | 10 |

収益性とAI活用度は評価・保存しますが、Scout総合点には含めません。

```text
total = round(
  Σ((score / 10) × weight) / Σ(known weights) × 100,
  1
)
```

成長性だけが`unknown`なら、データ充足率は80%です。

### 9.3 登録最低ライン

次をすべて満たす候補だけを登録対象とします。

- Scout総合点が70点以上
- 市場根拠が2件以上
- 根拠URLが1件以上
- AIの総合信頼度が0.7以上
- データ充足率が50%以上
- 重複判定で明確に別候補

該当候補がない場合は0件で正常終了します。

## 10. Scout候補IDと重複判定

### 10.1 Scout候補ID

`problem_key | audience_key | value_key`を次の規則で正規化し、SHA-256を計算します。

- Unicode NFKC
- lowercase
- 前後空白除去
- 連続空白を1個へ変換

```text
scout:v1:<sha256 hex>
```

### 10.2 重複判定

Notionの未着手、進行中、完了を含む全statusと、Scout生成／手動登録の全候補を比較対象とします。同一実行で生成した候補同士も比較します。

1. Scout候補IDが完全一致した場合は即`duplicate`
2. 完全一致しなかった候補をOpenAIで意味的に比較
3. 次の閾値をアプリ側で適用

| Decision | Confidence | Result |
| --- | ---: | --- |
| `duplicate` | 0.85以上 | 登録をskip |
| `distinct` | 0.85以上 | 登録最低ラインの評価へ進む |
| その他 | 任意 | `uncertain`として登録をskip |

`DuplicateAssessment`にはcandidate ID、decision、confidence、既存NotionページURL、判定理由を含めます。MVPでは既存Notionページを更新しません。

## 11. Notion契約

- `httpx`でNotion REST APIを使用
- `Notion-Version: 2026-03-11`
- `NOTION_DATA_SOURCE_ID`を使い、paginationして全ページを取得
- 作成直前にScout候補IDを再照会
- 総合点降順、candidate ID昇順で最大3件を1件ずつ作成
- 途中で作成に失敗した場合は停止し、作成済みページは残す
- 再実行時はScout候補IDで作成済み候補をskip

追加するNotion property:

| Property | Type | Value |
| --- | --- | --- |
| `登録元` | Select | `App Opportunity Scout` / `手動` |
| `Scout候補ID` | Rich text | `scout:v1:...` |
| `Scout総合点` | Number | 0〜100 |

既存ページはbackfillしません。`登録元`が空の既存ページも手動／legacy候補として重複比較へ含めます。

Scoutが設定する主な項目:

- アプリ名
- ステータス: 未着手
- 登録元: App Opportunity Scout
- Scout候補ID
- Scout総合点
- 登録日
- 需要、自分利用、開発速度、収益性、AI活用度
- 収益化案
- 対象
- 概要
- 次アクション

`区分`、`公開優先度`、`収益化方針`は人間の判断項目として自動設定しません。

ページ本文には成長性、差別化余地、学習・発信価値、AI活用案、根拠、仮定、データ充足率、
重複判定、GitHub Actions実行URLを公式block objectで記録します。

## 12. Slack契約

- Incoming Webhookへ`httpx`で1回POST
- plain-text fallbackとblocksを送信
- 毎回通知
- `@here`などのmentionは使用しない

成功通知:

- outcome
- sourceごとの状態
- 取得、生成、skip、登録件数
- 登録したNotion URL
- GitHub Actions実行URL

失敗通知:

- 最初の失敗原因
- 停止したstage
- sourceごとの状態
- GitHub Actions実行URL

それまでの処理が成功していてSlackだけ失敗した場合は終了コード6です。先に別のfatal errorが発生している場合は元の終了コードを保持し、Slack失敗もログへ記録します。

## 13. Pipeline

1. 設定と必須secret／variableを検証
2. AppleとProduct Huntを独立して取得
3. 1 source以上が成功したことを確認
4. 共通モデルへ正規化
5. snapshotを保存
6. 履歴比較と成長性計算
7. 最大30件へ事前選別
8. OpenAIで候補生成・採点
9. Notionの全候補を取得
10. 完全一致・意味的重複を判定
11. 登録最低ラインを適用し、最大3件を選択
12. Notionへ1件ずつ作成
13. Slackへ通知
14. `RunSummary`を確定し、Slack通知の結果を終了コードに反映

snapshotはOpenAI／Notion処理より前に保存します。snapshot保存、OpenAI、Notion全件取得、Notion作成の失敗はfatal errorです。候補0件、登録0件、1 sourceだけの成功は正常終了です。

## 14. エラーと終了コード

| Code | Meaning |
| ---: | --- |
| 0 | 正常、候補0件、登録0件、1 sourceのみ成功を含む |
| 2 | 設定、profile、secret、variable不正 |
| 3 | 両source失敗、またはsnapshot読書き失敗 |
| 4 | OpenAI refusal、incomplete、schema、context、API失敗 |
| 5 | Notion全件取得、schema、create失敗 |
| 6 | それまで成功したがSlack通知に失敗 |
| 7 | 想定外の内部エラー |

fatal error発生後も、Slack設定が利用できる場合は失敗通知を1回試みます。

ログはJSON Lines形式とし、次を基本項目にします。

- UTC timestamp
- `run_id`
- `stage`
- `level`
- `event`
- 匿名化したerror code

外部APIのresponse bodyや秘密値をログへ出力しません。通常HTTP timeoutは30秒、OpenAI timeoutは120秒とします。

## 15. GitHub Actions

- schedule: `17 22 * * 0`
- `workflow_dispatch`を有効化
- `concurrency.group: app-opportunity-scout`
- `cancel-in-progress: false`
- `permissions: contents: write`
- actionsはfull commit SHAでpin
- mainのcheckoutと`scout-data`用git worktreeを分離
- アプリへ`SCOUT_DATA_DIR`を渡す
- workflowが`scout-data`を非forceでcommit／push
- Artifactは`if: always()`、保持30日
- `scout-data`更新で当該workflowを再帰起動させない

長期保存するsnapshotと、30日で削除する障害調査用Artifactを混同しません。

## 16. 検証

標準コマンド:

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov=app_opportunity_scout --cov-report=term-missing --cov-fail-under=80
uv build
```

テスト方針:

- unit: 正規化、選別、ID、採点再計算、growth unknown、閾値、mapping、`respx`による外部API応答
- contract: OpenAI Pydantic schema、snapshot v1、Notion property mapping
- E2E: 連携済みの既存Notionアプリ候補DBとSlackに対して`workflow_dispatch`を実行し、既登録の`Scout候補ID`を再登録しないこと。市場データは変動するため、異なる候補が追加されることは許容する
- 通常のunit testでは実APIを呼ばない

## 17. 完了済みの実装順

1. #2 Python基盤とユーザープロフィール
2. #3 Apple Source
3. #4 Product Hunt Source
4. #5 正規化・事前選別
5. #6 snapshot・成長性
6. #7 OpenAI候補生成・採点
7. #8 Notion全件取得・重複判定
8. #9 Notion schema・登録
9. #10 Slack通知
10. #11 GitHub Actions統合
11. #12 E2E検証
12. #25 Sandbox連携設定と実E2E検証
13. #26 既存Notionアプリ候補DBへの登録対応

実装IssueはbranchとPRを完了してから次へ進めています。#25は外部設定・運用として完了し、コード変更はありません。

## 18. MVPで作らないもの

- Web UI、管理画面
- 常時稼働サーバー
- ローカル手動運用を前提としたCLI
- Google Trends、Google Play
- Apple、Product Hunt、Google Play画面のスクレイピング
- Appleレビュー本文の収集
- 外部DB
- ログイン、ユーザー管理
- 課金、広告SDK、解析SDK
- Scout自体の公開サービス化、販売、収益化
- Slackからの操作や対話
- 既存Notion候補の自動更新
- AI App Incubatorとの自動連携
- 複数AIプロバイダー
- OpenAI API失敗時の自動リトライ

## 19. 参考資料

- [Python 3.13](https://www.python.org/downloads/)
- [actions/setup-python](https://github.com/actions/setup-python)
- [uv: Working on projects](https://docs.astral.sh/uv/guides/projects/)
- [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
- [Notion: Query a data source](https://developers.notion.com/reference/query-a-data-source)
- [Product Hunt API v2](https://api.producthunt.com/v2/docs)
- [Slack Incoming Webhooks](https://api.slack.com/messaging/webhooks)
- [Apple iTunes Lookup examples](https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/LookupExamples.html)
