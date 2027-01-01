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


## API分類との比較（任意のシャドー分析）

通常の週次Scout・上記のオフライン集計は変更しない。API分類だけを別コマンドで実行し、
従来の人手分類（参照ラベル）との差を確認する。機会スコア・需要・収益性を算出しない。
定期実行・自動採用・Notion登録・Slack通知はしない。

匿名化済み要旨だけを、ローカルの一意な照合ID（r001〜r999）で対応付ける。
アプリ名、投稿者、原文、URL、個人情報、認証情報、評価・日時は含めない。
入力作成者が匿名化を確認する。APIへの送信対象は要旨とIDのみ。
最大30件、要旨300文字、入力ファイル24KiB。以下は合成データの例。

入力（input.json）:

```json
[
  {"id": "r001", "summary_ja": "以前は不便だったが解決した"}
]
```

独立参照ラベル（reference.json）:

```json
{
  "predictions": [
    {
      "id": "r001",
      "readable": true,
      "complaint": true,
      "request": false,
      "payment": "none",
      "conditional_interest": false
    }
  ]
}
```

参照側はAPIへ送信しない。同じ要旨を従来の分類で先に確認し、
「不満」「欲しい機能」、支払理由・購入報告をそれぞれ上の項目に対応させる。
条件付き購入意向は旧集計に専用項目がないため、要旨を読み、別途明示有無を記録する。
判読不能なら3つの真偽値はnull、paymentはunknown。
支払報告なしはnone、理由不明の購入報告はpurchase_only、明示支払理由はexplicit_paid_reason。

```sh
uv run python -m app_opportunity_scout.shadow_review input.json --reference reference.json --dry-run
```

既定はdry-runで、キー参照や通信なし。件数、見積上限のみを出力する。
実際の呼び出しは、本人専用の承認済みクラウド分析環境で、残クレジット・モデルの現在料金・
匿名化・専用ネットワーク制限を確認したときだけ手動で実行する。
通常の週次環境・Mac・一般の開発環境では実行しない。
OpenAI-hosted環境のネットワーク秘密情報は承認済みHTTPSホストへの通信でのみ置換される
プレースホルダーとして扱う（[OpenAI Vaults](https://developers.openai.com/api/docs/guides/agents-api/tools/vaults)）。
専用環境にすでに設定されたネットワーク秘密情報の変数名がOPENAI_API_KEYである場合、
下記の手順で、そのプレースホルダーのみを実行プロセスの専用変数に別名設定する。
コードは通常のOPENAI_API_KEYへフォールバックしない。実際の鍵を取得・表示・コピーしない。
依存関係を先に準備し（uv sync --frozen）、実行時には同期しない。シェルのトレースは無効にする。

```sh
set +x
SCOUT_SHADOW_OPENAI_API_KEY="${OPENAI_API_KEY:?dedicated network secret unavailable}" \
  uv run --frozen --no-sync python -m app_opportunity_scout.shadow_review input.json \
    --reference reference.json --execute --managed-network --anonymized --max-usd 0.15
```

SCOUT_SHADOW_OPENAI_API_KEY のみを参照。固定のOpenAI HTTPS宛先に最大1リクエスト、
リトライ・リダイレクトなし、30秒の各通信タイムアウトとPOSIXの60秒の総期限、
TLS証明書・ホスト名検証を有効にし、出力最大4000トークン、
最大見積$0.15。通常料金（入力100万トークン$1、出力$5）での保守的な見積であり、
実トークン数・最新料金・残クレジット・サービス側の絶対的な課金上限を保証するものではない。
料金やモデル条件が変わった場合は実行せず見直す。
失敗時は自動再実行せず、応答や要旨は出力しない。
結果は一致数、項目別不一致数、不一致IDと項目、トークン利用量と通常料金換算のみ。
不一致は人が確認し、分類の強制置換や製品判断に直結させない。
AIの推測や誤分類の可能性があり、参照ラベル自身も絶対的な正解ではない。


### 専用環境の通信経路の確認

通常の環境変数にHTTPSプロキシが設定されていない場合でも、上記のコマンドは
プラットフォームのネットワーク制限が有効な本人専用環境でのみ実行する。
HTTPSプロキシが設定されている場合は、そのプロキシが環境管理者により承認済みの管理プロキシである
ことを設定情報と照合し、同じURLを追加引数 --trusted-https-proxy に指定する。
任意のプロキシへの切り替えは不可。許可されるのは認証情報なしの明示的なHTTP CONNECTプロキシのみ。
一致しない設定、未確認のプロキシ、HTTPS宛先のプロキシ除外、またはHTTPS用の設定がなく
ALLプロキシだけが設定されている場合は停止する。
管理された証明書設定はPythonの既定TLS検証で使用する。CA検証を無効化しない。
ネットワーク制限や既存の専用秘密情報を変更しない。

設定情報を確認するときは実APIを呼ばず、プロキシのURL全体や値・鍵を出力せず、以下のように
通信経路のメタデータだけを確認する。表示内容だけで管理プロキシと決めつけず、専用環境の
承認済み構成と照合する。照合できない場合は実行しない。

```sh
python - <<'PY'
import os
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

proxy = getproxies()
https = urlsplit(proxy.get("https", ""))
print({
    "https_proxy_scheme": https.scheme or None,
    "https_proxy_host": https.hostname,
    "https_proxy_port": https.port,
    "proxy_has_auth": bool(https.username or https.password),
    "all_proxy_configured": bool(proxy.get("all")),
    "openai_proxy_bypass": proxy_bypass("api.openai.com"),
    "ssl_cert_file_configured": bool(os.environ.get("SSL_CERT_FILE")),
    "ssl_cert_dir_configured": bool(os.environ.get("SSL_CERT_DIR")),
})
PY
```
