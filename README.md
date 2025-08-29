# YouTube 要約アプリ（Flask / App Engine / Vertex AI）

このリポジトリは、YouTube の字幕を取得して Gemini（Vertex AI）で要約を生成する Flask Web アプリです。

## 目的
- YouTube URL を入力すると、字幕を取得して要約を表示します。
- Google OAuth2 によるログインでアクセスを制限します。
- 機密情報は Google Secret Manager で管理することを想定しています。

## 前提
- Google Cloud SDK がインストールされており `gcloud` が利用可能であること
- GCP プロジェクトが作成済みであること（例: `PROJECT_ID`）
- App Engine アプリが初期化済み（必要なら `gcloud app create --project=PROJECT_ID`）
- ローカルでは Python 3.10+ と `pip` が利用可能であること

## 依存関係をインストール（ローカル開発）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## ローカル実行
- ローカルで動かす場合は `.env` に必要な環境変数を置いてください（開発のみ）。

例 (`.env`):
```
FLASK_SECRET_KEY=your-local-flask-secret
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
AUTHORIZED_EMAIL=you@example.com
GCP_PROJECT=your-gcp-project-id
```

その後:

```bash
export FLASK_ENV=development
python main.py
```

ブラウザで `http://127.0.0.1:8080` にアクセスします。

## Secret Manager を使ったシークレット管理（推奨）
本番環境では `app.yaml` に平文シークレットを置かず、Secret Manager の secret resource name（例: `projects/PROJECT_ID/secrets/FLASK_SECRET_KEY/versions/latest`）を環境変数として渡す運用を推奨します。

### シークレットの作成例
以下はローカル端末で実行する例です。`PROJECT_ID` を置き換えてください。

```bash
PROJECT_ID=your-gcp-project-id
# Flask secret
echo -n 'REPLACE_WITH_RANDOM_SECRET' | gcloud secrets create FLASK_SECRET_KEY --data-file=- --replication-policy="automatic" --project=${PROJECT_ID}

# OAuth クライアントID/SECRET をそれぞれ Secret に格納する場合（例）
echo -n 'your-client-id' | gcloud secrets create OAUTH_CLIENT_ID --data-file=- --replication-policy="automatic" --project=${PROJECT_ID}
echo -n 'your-client-secret' | gcloud secrets create OAUTH_CLIENT_SECRET --data-file=- --replication-policy="automatic" --project=${PROJECT_ID}
```

必要に応じてシークレットのバージョンを追加する場合:

```bash
# 値を更新したいとき
echo -n 'new-value' | gcloud secrets versions add FLASK_SECRET_KEY --data-file=- --project=${PROJECT_ID}
```

### App Engine のサービスアカウントにアクセス権を付与
App Engine が Secret Manager の値を読めるようにサービスアカウントに権限を付与します。

```bash
SERVICE_ACCOUNT=${PROJECT_ID}@appspot.gserviceaccount.com
gcloud secrets add-iam-policy-binding FLASK_SECRET_KEY \
  --member="serviceAccount:${SERVICE_ACCOUNT}" \
  --role="roles/secretmanager.secretAccessor" \
  --project=${PROJECT_ID}

# 同様に OAUTH_CLIENT_* も付与
```

### `app.yaml` の env に Secret Resource を設定
`app.yaml` の該当 env 値に Secret Manager の resource name（例: `projects/PROJECT_ID/secrets/FLASK_SECRET_KEY/versions/latest`）を入れてください。

例（`app.yaml` 内）:

```yaml
env_variables:
  FLASK_SECRET_KEY: projects/your-gcp-project-id/secrets/FLASK_SECRET_KEY/versions/latest
  GOOGLE_CLIENT_ID: projects/your-gcp-project-id/secrets/OAUTH_CLIENT_ID/versions/latest
  GOOGLE_CLIENT_SECRET: projects/your-gcp-project-id/secrets/OAUTH_CLIENT_SECRET/versions/latest
  AUTHORIZED_EMAIL: 'you@example.com'
  GCP_PROJECT: 'your-gcp-project-id'
```

> 注意: このリポジトリの `main.py` は環境変数に Secret Manager の resource name を渡す設計を想定しています。

## デプロイ（App Engine）

```bash
gcloud app deploy app.yaml --project=${PROJECT_ID}
```

デプロイ後、App Engine のサービスアカウントに Secret Manager へのアクセス権があることを確認してください。

## 注意事項
- `templates/index.html` は AI の出力を HTML エスケープして表示するように変更済みです（XSS 対策）。
- Gemini（Vertex AI）へのリクエストは大きなテキストを送るとコスト・タイムアウトのリスクがあるため、長い字幕はチャンク化して段階的に要約することを検討してください。
- `app.yaml` に秘密を平文で残さないでください。公開リポジトリに機密が残ると重大なセキュリティリスクになります。

## トラブルシューティング
- Secret Manager から値が取得できない場合は、サービスアカウントの権限（roles/secretmanager.secretAccessor）とシークレット名を確認してください。
- OAuth の redirect URI は `create_client_config()` が使用する URL と一致させる必要があります（デプロイ先のルートに合わせて OAuth クライアントを設定してください）。

---
必要であれば、README にデプロイ用のワンライナーや CI 設定（GitHub Actions）のサンプルを追加します。どれを追加しますか？（例: `gcloud` コマンド群、GitHub Actions）
