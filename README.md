# App Opportunity Scout

App Opportunity Scoutは、Apple公式データとProduct Huntから市場シグナルを週次収集し、個人開発向けのアプリ候補を提案する非商用の自動バッチです。

ルールベースで市場データを最大30件へ絞ったあと、OpenAIで候補を生成・採点します。Notion内の全候補と保守的に重複判定し、登録基準を満たす上位最大3件だけを追加して、実行結果をSlackへ通知します。

## MVPの処理フロー

1. GitHub Actionsを毎週月曜7:17 JSTに実行する
2. Apple公式RSS／iTunes Lookup APIとProduct Hunt APIから市場データを取得する
3. 取得結果を共通形式へ正規化し、週次snapshotを保存する
4. ルールベースでOpenAIへ渡すデータを最大30件へ絞る
5. OpenAI Responses APIで候補を最大5件生成・採点する
6. Notionの全候補と完全一致・意味的重複を判定する
7. 登録基準を満たす上位最大3件をNotionへ追加する
8. 成功、新規0件、部分失敗、全体失敗をSlackへ通知する

## 主な設計方針

- UIや常時稼働サーバーを持たないPython 3.13の週次バッチ
- パッケージと依存関係はuvで管理
- 外部データ取得層と候補評価層を共通のdomainモデルで分離
- OpenAI Responses APIとStructured Outputsを使用
- Scout候補IDの完全一致を優先し、意味的重複が曖昧な候補は登録しない
- 成長性データが不足している場合は0点にせず、判明項目だけで再計算
- 長期履歴は`scout-data`ブランチ、調査用データは30日保持のActions Artifactへ保存
- 一方の市場データ取得に失敗しても継続し、両方失敗した場合は登録前に中断
- APIキー、Webhook URL、AIプロンプト全文をGitや長期snapshotへ保存しない

詳細なモジュール構成、データ契約、採点、重複判定、エラー処理は[docs/mvp-architecture.md](docs/mvp-architecture.md)を参照してください。

## 技術構成

| 用途 | 採用技術 |
| --- | --- |
| Language | Python 3.13 |
| Dependency management | uv |
| Validation | Pydantic v2 / pydantic-settings |
| HTTP | httpx |
| AI | OpenAI Responses API / Structured Outputs |
| Market sources | Apple公式RSS / iTunes Lookup API / Product Hunt API |
| Output | Notion API / Slack Incoming Webhook |
| Long-term storage | `scout-data`ブランチのJSON |
| Short-term storage | GitHub Actions Artifact（30日） |
| Quality | Ruff / mypy / pytest |

## 設定

候補を自分向けに評価するため、秘密情報を含まない`config/profile.yaml`をリポジトリで管理します。

```yaml
preferred_platforms: [web]
preferred_technologies: [python]
interests: []
excluded_domains: []
max_mvp_days: 14
existing_apps: []
```

GitHub Actionsでは次の設定を使用します。

ワークフローは毎週月曜 7:17 JST（`17 22 * * 0`）に実行され、障害復旧・確認用に
`workflow_dispatch` も利用できます。初回実行では履歴専用の `scout-data` ブランチを作成します。
リポジトリ設定で Actions の **Read and write permissions** を許可してください。

### Secrets

- `OPENAI_API_KEY`
- `PRODUCT_HUNT_TOKEN`
- `NOTION_TOKEN`
- `SLACK_WEBHOOK_URL`

### Variables

- `OPENAI_MODEL`
- `NOTION_DATA_SOURCE_ID`

秘密値はリポジトリへコミットしません。

### Slack Incoming Webhookの初回設定

専用のSlackチャンネルを作成し、Slack AppのIncoming Webhooksでそのチャンネル用のWebhookを追加します。
発行されたURLはGitHub ActionsのRepository secret `SLACK_WEBHOOK_URL`へ保存してください。Webhook URLを
`config/`、fixture、ログ、Artifactへ保存してはいけません。通知には成功、新規候補0件、部分成功、失敗の
いずれでも、取得・生成・登録件数、重複／要確認／根拠不足、登録済みNotion URL、Actions実行URLを含めます。
Slackへの送信に失敗した場合は、パイプラインがそれまで成功していれば終了コード6で失敗させます。

### Notionデータソースの初回設定

Notion Integrationに既存のアプリ候補データベースを共有し、`NOTION_TOKEN`と
`NOTION_DATA_SOURCE_ID`を設定します。初回実行時は
`NotionCandidateRepository.ensure_scout_properties()`が次のプロパティだけを追加します。
既存ページの更新やbackfillは行いません。

| Property | Type | Value |
| --- | --- | --- |
| `登録元` | Select | `App Opportunity Scout` / `手動` |
| `Scout候補ID` | Rich text | `scout:v1:...` |
| `Scout総合点` | Number | 0〜100 |

登録時は既存の`アプリ名`、`ステータス`、`需要`、`自分利用`、`開発速度`、`収益性`、
`収益化案`、`AI活用度`、`対象`、`概要`、`次アクション`プロパティを使用します。
`区分`、`公開優先度`、`収益化方針`は設定しません。行の詳細ページには成長性、差別化余地、
学習・発信価値、AI活用案、市場根拠、仮定、データ充足率、重複判定、GitHub Actions実行URLを記録します。

## 開発時の検証

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov=app_opportunity_scout --cov-report=term-missing --cov-fail-under=80
uv build
```

これらのコマンドは現在の`main`ブランチで実行できます。

## スコープ外

- Web UI、管理画面、常時稼働サーバー
- ローカル手動運用を前提としたCLI
- Google Trends、Google Play
- Appleレビュー本文の収集や画面スクレイピング
- 外部DB、ログイン、ユーザー管理
- Scout自体の公開サービス化、販売、収益化
- 複数AIプロバイダー
- OpenAI API失敗時の自動リトライ
- 既存Notion候補の自動更新
- AI App Incubatorとの自動連携

Scout自体は非商用ですが、Scoutが提案する候補アプリには収益化案と収益性の評価を含めます。

## 実装済みのロードマップ

次のIssueはすべて完了しています。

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

要件の原本は[Notionの要件定義](https://app.notion.com/p/3a363c1fa4b38154b76bdae59dd5a17c)、確定した設計判断は[Issue #1](https://github.com/mytysoldier/app-opportunity-scout/issues/1)で管理しています。

## AIエージェント向けルール

作業ルールは[AGENTS.md](AGENTS.md)にまとめています。実装前に対象Issueの目的、実装範囲、受け入れ条件、スコープ外、依存Issueを確認してください。
