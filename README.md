# business-cards

名刺管理ローカル Web アプリ。`data/inbox/` に名刺画像を放り込むと、Gemini Vision で氏名・会社・連絡先を構造化して保存。左に画像（拡大可）、右にフィールドの 2 カラム UI。

## セットアップ

```bash
cd ~/claude-hub/business-cards
pip install -r requirements.txt
cp config.json.example config.json
# config.json を編集して gemini_api_key を入れる
```

## 起動

```bash
python app.py            # localhost:5003
python app.py --lan      # 0.0.0.0:5003 （Mac 2 台目から見たい時）
```

ブラウザで `http://localhost:5003` を開く。

## 使い方

1. `data/inbox/` に名刺画像（JPG / PNG / HEIC）を放り込む
2. ブラウザで「未処理」リンクをクリック
3. 「OCR 実行」ボタン → 自動で氏名・会社・連絡先が抽出される
4. 詳細画面で補正 → 保存

画像をクリックすると拡大モーダル（ESC で閉じる）。

## ディレクトリ

```
business-cards/
├── app.py                # Flask 本体
├── ocr.py                # Gemini Vision 抽出
├── db.py                 # SQLite ヘルパー
├── templates/            # Jinja2
├── static/               # CSS
└── data/
    ├── cards.db          # SQLite
    ├── inbox/            # ★ ここに画像を入れる
    ├── processed/        # OCR 済み画像（DB から参照）
    ├── .image_cache/     # サムネイル
    └── .trash/           # 破棄した inbox 画像の退避先
```

## 設定

`config.json`:
- `gemini_api_key`: Gemini API キー（環境変数 `GEMINI_API_KEY` があれば優先）
- `gemini_model`: 既定 `gemini-2.0-flash`
- `port`: 既定 `5003`
- `default_category`: 新規登録時の初期カテゴリ

## カテゴリ

`個人 / webdesign / 物販 / その他` の 4 つ。一覧画面でフィルター可能。
