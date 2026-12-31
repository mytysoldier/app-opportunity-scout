# 競合レビュー要旨のオフライン集計

通常の週次Scoutと別コマンド。公開レビューを別途確認し、投稿者名・原文・個人情報・認証情報を含まない短い日本語要旨にしたJSONのみを読み取る。ネットワーク接続、AI、外部保存・通知を行わない。

```sh
uv run python -m app_opportunity_scout.review_report path/to/anonymized-seed.json
```

既存の `python -m app_opportunity_scout` とは独立している。標準出力に集計JSON、無効な入力は標準エラーに概要を表示して終了コード2。外部サービスに書き込まず、入力本文・テーマ・URLを出力に再掲しない。

入力の最小例（架空の要旨。実レビューやApp Storeの実在を主張しない）：

```json
{
  "schema_version": "0.1",
  "checked_date_jst": "2026-12-31",
  "reviews": [
    {
      "app_id": 123456789,
      "region": "jp",
      "date": "2026-12-01",
      "rating": 5,
      "summary_ja": "準備がわかりやすいとの報告",
      "labels": ["既存競合解決済み", "RRMの機会"],
      "theme": "事前準備",
      "payment_evidence": "none",
      "source_url": "https://itunes.apple.com/jp/rss/customerreviews/page=1/id=123456789/sortby=mostrecent/json",
      "primary": true,
      "category": "RRM"
    }
  ]
}
```

- 対象はRRM・MOTION INKのJP/USの公開レビューの匿名化済み要旨。最大100件/128KiB、要旨300文字。日付は取得日以前。要旨の長さはトークン数ではない。
- 同一アプリ、地域、日付、評価、正規化した要旨が同じものを保守的に重複とみなす。別のレビューでも一致することがある。重複時に分類/主要対象などが矛盾する場合は失敗させる。
- 判読不能は解釈/支払理由を含めない。主候補・参考、JP/US、1年以上前、明示支払理由と購入報告のみを区別する。古い不具合は現行版で再現する保証がなく、レビュー数は売上・需要・CVRを意味しない。
- 要旨の匿名性・実際のレビュー出典やラベルの妥当性は入力作成者が確認する。この集計は出典URLの形を照合するだけで、取得や独立した証拠確認はしない。ルートの追加メタデータは集計に使わない。

API分類、専用キー、トークン上限・失敗/予算停止、実レビューの自動取得は別の承認済み後続作業で扱う。今回のCLIは既存キーを参照せず、APIを呼ばない。既存の通常バッチ、Notion登録・Slack通知・Actionsには変更を加えない。
