# APEX DAILY NEWS（Apex Legends ニュース自動監視・新聞化・Discord配信）

GitHub Actions で JST 10:00〜22:00 の2時間おきに3サイトを監視し、新着記事があれば
Claude で要約して **新聞風Webサイト（GitHub Pages）** と **Discord通知** を自動生成します。

## 構成

```
.github/workflows/digest.yml   定時実行(cron)+手動実行、状態コミット、Pagesデプロイ
targets.json                   監視対象リスト（URL・記事URLパターン・本文セレクタ等）
requirements.txt
scripts/
  main.py        全体制御（差分検知・初回ベースライン・保存）
  crawler.py     2段階クロール（①フィード/一覧→個別URL ②個別ページ→本文）
  summarizer.py  Claude API で要約・カテゴリ分類（失敗時は簡易要約で継続）
  render.py      新聞風 index.html 生成（CSS/JS内蔵・レスポンシブ・ダークモード）
  notify.py      Discord Webhook 送信（embed分割・レート制限対応）
state/seen.json      配信済み個別記事URL（自動更新・自動コミット）
data/articles.json   紙面の蓄積データ（号・記事）
docs/index.html      公開ページ（自動生成）
tests/test_offline.py ネットワーク不要の動作テスト
```

## 処理の流れ

1. **一覧取得**: `feed_url` があればRSSを優先（順序・日付が確実でノイズがない）。
   使えなければ `list_url` の静的HTMLからリンク抽出 → それでも0件なら Playwright でJS描画して再抽出。
   `article_url_pattern`（正規表現）に一致し `exclude_patterns` に当たらないURLだけを個別記事とみなす。
2. **差分検知**: `state/seen.json` と照合し未配信URLだけを抽出。
   - サイト初回: 直近 `initial_limit` 件（既定2）だけ配信し、残りは配信済みとして登録（大量通知防止）
   - 通常時: サイトごと最大 `max_new_per_run` 件（既定5）、全体で最大12件。超過分は次回へ
3. **本文取得**: 個別記事ページへアクセスし本文を抽出（短すぎればブラウザ描画で再試行）。
   失敗したURLは次回再試行し、3回失敗したらタイトルのみで配信。
4. **要約**: Claude が見出し・3行要約・記事ごとの要点・カテゴリを JSON で返す。
   公式/ニュース/リークの区別は Claude ではなく `targets.json` の `kind` で確定させる。
5. **配信**: Discord に送信 → **成功してから** 状態・データ・サイトを保存してコミット → Pages にデプロイ。
   Discord送信に失敗した場合は状態を保存しないため、次回に再配信されます。
6. 新着0件なら Discord には何も送りません。

## セットアップ手順

1. **リポジトリ作成**: このフォルダ一式を新しい GitHub リポジトリに push。
   （Public 推奨。Private で GitHub Pages を使うには有料プランが必要）
2. **Discord Webhook 作成**: 通知先チャンネルの「チャンネル編集 → 連携サービス → ウェブフック → 新しいウェブフック」→ URLをコピー。
3. **Claude API キー**: https://console.anthropic.com/ で API キーを発行。
4. **Secrets 登録**: リポジトリの Settings → Secrets and variables → Actions → *Secrets* タブ
   - `ANTHROPIC_API_KEY` … Claude API キー
   - `DISCORD_WEBHOOK_URL` … Webhook URL
5. **Variables（任意）**: 同じ画面の *Variables* タブ
   - `CLAUDE_MODEL` … 使用モデル（未設定なら `claude-sonnet-5-5`。コスト重視なら `claude-haiku-5-5`）
   - `SITE_URL` … 独自ドメイン等を使う場合のみ。未設定なら `https://<owner>.github.io/<repo>/` を自動使用
6. **GitHub Pages 有効化**: Settings → Pages → Build and deployment → Source を **GitHub Actions** に。
7. **Actions の書き込み権限**: Settings → Actions → General → Workflow permissions を
   **Read and write permissions** に（state/seen.json の自動コミットに必要）。

## 初回テスト手順

1. **ローカル（任意）**: `pip install -r requirements.txt && python tests/test_offline.py`
   → `ALL TESTS PASSED` が出ればロジックは正常。
2. **DRY RUN**: Actions タブ → *APEX DAILY NEWS digest* → *Run workflow* → `dry_run` にチェックして実行。
   実サイトを取得・要約し、Discord送信と状態保存は行いません。
   実行結果ページの **Artifacts → dry-run** をダウンロードすると `index.html`（紙面）と
   `discord_payloads.json`（送信予定内容）を確認できます。Summary に各サイトの取得件数が出ます。
3. **本番初回**: `dry_run` のチェックを外して実行。各サイト直近2件（計最大6件）が Discord に届き、
   `state/seen.json` が自動コミットされ、Pages に紙面が公開されます。
4. **もう一度手動実行**: 新着がなければ Discord に何も届かないことを確認。
5. 以降は cron で自動実行されます。

## state/seen.json の初期設定方針

- リポジトリには `{"version":1,"sites":{},"fetch_failures":{}}` の空状態でコミットしておく。
- サイトIDが `sites` に無い＝初回とみなし、直近 `initial_limit` 件のみ配信・残りをベースライン登録。
  後から `targets.json` にサイトを追加した場合も同じ挙動になるので、追加時に大量通知されません。
- 全部を配信し直したい場合は、該当サイトのキーを `sites` から削除してコミット。
- 1サイトあたり最新1500件まで保持（古いものから自動削除）。

## 運用・調整のポイント

- **サイト構造が変わったとき**: Actions の Summary で「一覧取得 ❌」が出ます（ワークフローの警告にも表示）。
  `article_url_pattern` と `body_selectors` を見直してください。全サイト失敗時はジョブが失敗扱いになり、GitHub からメール通知が届きます。
- **ノイズURLが混ざるとき**: `exclude_patterns` に部分文字列を追加（`\` 始まりは正規表現扱い）。
- **JS描画サイト**: `render` を `"browser"` にすると常に Playwright で取得（遅くなるので必要なサイトだけ）。
  `"static"` は Playwright を使わない、`"auto"` は失敗時だけ使う。
- **cron の遅延**: GitHub の定時実行は混雑時に数分〜数十分遅れることがあります。厳密な時刻は保証されません。
- **60日ルール**: リポジトリに60日間活動がないと定時実行が自動停止します。新着があれば自動コミットされるので通常は問題ありませんが、
  停止した場合は Actions タブから再度有効化してください。
- **Discordの紙面リンク**: Pages のデプロイは Discord 送信の直後に走るため、通知直後の1〜2分は新しい号が反映されていないことがあります。
- **コスト**: 1回あたり記事数件×本文最大6000字の入力。Haiku に切り替えるとさらに安くなります。
- **アクセスマナー**: リクエスト間に1.5秒の待機を入れ、2時間おきの低頻度にしています。各サイトの利用規約・robots.txt も確認のうえ運用してください。
- **要約の正確性**: 要約はAI生成です。紙面とDiscordには必ず元記事リンクを付け、リーク記事には未確定の注記を出しています。
